import io
import logging
import os
from datetime import date

from django.conf import settings
from django.contrib.staticfiles import finders

from django.shortcuts import render, redirect, get_object_or_404
from django.contrib import messages
from django.db import transaction
from django.http import HttpResponse
from django.template.loader import render_to_string
from xhtml2pdf import pisa

from ...decorators import superuser_required
from ...models import (
    Periode,
    Kriteria,
    Alternatif,
    Utility,
    PerhitunganSmart,
    HasilSmart,
)
from ...spk import (
    SmartCalculator,
    get_hasil_dari_db,
    cek_kelengkapan_penilaian,
)

logger = logging.getLogger(__name__)


# ============================================================
# HELPER
# ============================================================
def _validasi_bulan_tahun(bulan, tahun):
    """
    Mengubah bulan & tahun menjadi angka dan memastikan nilainya wajar.
    Mengembalikan (bulan, tahun), atau None kalau tidak valid.
    """
    try:
        bulan = int(bulan)
        tahun = int(tahun)
    except (TypeError, ValueError):
        return None

    if not 1 <= bulan <= 12:
        return None

    if not 2000 <= tahun <= 2100:
        return None

    return bulan, tahun


def _link_callback(uri, rel):
    """
    xhtml2pdf tidak mengerti URL seperti /static/img/logo.jpeg, jadi harus
    diterjemahkan ke lokasi file di disk. Tanpa ini gambar/logo di PDF kosong
    ("Could not get image data from src attribute").
    """
    uri = (uri or '').strip()          # buang spasi nyasar di src="..."
    static_url = settings.STATIC_URL or '/static/'

    if uri.startswith(static_url):
        relatif = uri[len(static_url):]

        # Mode development: cari lewat STATICFILES_DIRS dan folder static tiap app.
        path = finders.find(relatif)

        # Mode produksi: file sudah dikumpulkan collectstatic ke STATIC_ROOT.
        if not path and settings.STATIC_ROOT:
            kandidat = os.path.join(settings.STATIC_ROOT, relatif)
            if os.path.isfile(kandidat):
                path = kandidat

        if path:
            return path

    return uri


def _susun_data_laporan(hasil):
    """
    Menyusun data laporan dari hasil SMART yang tersimpan.

    Kolom kriteria diambil dari kriteria yang BENAR-BENAR dipakai saat SMART
    diproses (dibaca dari detail_kriteria hasil), bukan dari kriteria aktif
    saat ini. Jadi laporan lama tidak rusak kalau kriteria diubah/dinonaktifkan
    setelah perhitungan.

    Mengembalikan (hasil_matrix, hasil_ranking, daftar_kriteria, kode_terhitung).
    """
    kode_terhitung = {
        d['kriteria_kode']
        for h in hasil
        for d in h['detail_kriteria']
    }

    daftar_kriteria = list(
        Kriteria.objects
        .filter(kode__in=kode_terhitung)
        .order_by('urutan', 'kode')
    )

    # Bobot yang tampil di laporan = bobot saat perhitungan (ternormalisasi x 100),
    # bukan bobot kriteria hari ini yang mungkin sudah diubah.
    bobot_hitung = {}
    for h in hasil:
        for d in h['detail_kriteria']:
            bobot_hitung.setdefault(d['kriteria_kode'], d['bobot_ternormalisasi'])
    for k in daftar_kriteria:
        w = bobot_hitung.get(k.kode)
        k.bobot_laporan = round(w * 100, 2) if w is not None else None

    for h in hasil:
        detail_map = {d['kriteria_kode']: d for d in h['detail_kriteria']}
        h['matrix'] = [detail_map.get(k.kode) for k in daftar_kriteria]

    hasil_matrix = sorted(hasil, key=lambda h: h['nama'].lower())
    hasil_ranking = sorted(hasil, key=lambda h: h['ranking'])

    return hasil_matrix, hasil_ranking, daftar_kriteria, kode_terhitung


@superuser_required
def smart_pilih_periode(request):
    """
    Admin pilih bulan & tahun untuk proses SMART. Kalau periode itu
    belum punya penilaian lengkap, arahkan balik buat isi dulu.
    """
    bulan = request.GET.get('bulan')
    tahun = request.GET.get('tahun')

    if bulan and tahun:
        hasil_validasi = _validasi_bulan_tahun(bulan, tahun)

        if hasil_validasi is None:
            messages.error(request, 'Bulan atau tahun tidak valid.')
        else:
            bulan, tahun = hasil_validasi
            periode = Periode.objects.filter(bulan=bulan, tahun=tahun).first()

            if not periode:
                messages.warning(request, "Periode ini belum ada. Isi absensi dan penilaian terlebih dahulu.")
                return redirect('absensi_bulanan')

            # Cek kelengkapan penilaian
            cek = cek_kelengkapan_penilaian(periode)
            if not cek['valid']:
                messages.warning(request, cek['pesan'])
                return redirect('penilaian_list')

            return redirect('preview_smart', periode_id=periode.id)

    tahun_sekarang = date.today().year
    context = {
        'daftar_bulan': list(enumerate(Periode.BULAN_LABEL))[1:],
        'daftar_tahun': range(tahun_sekarang - 2, tahun_sekarang + 2),
        'bulan_default': date.today().month,
        'tahun_default': tahun_sekarang,
    }
    return render(request, 'admin_panel/smart_pilih_periode.html', context)


# ============================================================
# PROSES SMART
# ============================================================
@superuser_required
def smart_list(request):
    """
    Daftar semua periode yang sudah pernah diproses SMART-nya,
    plus tombol untuk memproses periode baru.
    """
    daftar_periode = (
        Periode.objects
        .filter(alternatif__hasil__isnull=False)
        .distinct()
        .order_by('-tahun', '-bulan')
    )
    context = {'daftar_periode': daftar_periode}
    return render(request, 'admin_panel/smart_list.html', context)


@superuser_required
def smart_proses_form(request):
    """
    Form pilih bulan & tahun, submit langsung menjalankan SmartCalculator
    untuk periode tsb. Periode yang belum ada tidak dibuat di sini,
    supaya tidak muncul periode kosong dari salah pilih bulan.
    """
    if request.method == 'POST':
        hasil_validasi = _validasi_bulan_tahun(
            request.POST.get('bulan'),
            request.POST.get('tahun')
        )

        if hasil_validasi is None:
            messages.error(request, 'Bulan atau tahun tidak valid.')
            return redirect('smart_proses_form')

        bulan, tahun = hasil_validasi
        periode = Periode.objects.filter(bulan=bulan, tahun=tahun).first()

        if not periode:
            messages.warning(
                request,
                f"Periode {Periode.BULAN_LABEL[bulan]} {tahun} belum ada. "
                f"Isi absensi dan penilaian terlebih dahulu."
            )
            return redirect('absensi_bulanan')

        # Cek kelengkapan penilaian sebelum proses SMART
        cek = cek_kelengkapan_penilaian(periode)
        if not cek['valid']:
            messages.warning(request, cek['pesan'])
            return redirect('penilaian_list')

        try:
            # atomic: kalau perhitungan gagal di tengah jalan, hasil lama
            # tidak ikut terhapus setengah-setengah.
            with transaction.atomic():
                calc = SmartCalculator(periode_id=periode.id)
                calc.hitung()

            messages.success(request, f"Perhitungan SMART untuk {periode} berhasil diproses.")
            return redirect('smart_detail', periode_id=periode.id)
        except ValueError as e:
            messages.error(request, str(e))
            return redirect('smart_proses_form')
        except Exception:
            # Detail error lengkap tercetak di terminal untuk debugging.
            logger.exception("Gagal memproses SMART untuk periode %s", periode)
            messages.error(
                request,
                "Terjadi kesalahan saat memproses SMART. "
                "Periksa data kriteria, bobot, dan penilaian, lalu coba lagi."
            )
            return redirect('smart_proses_form')

    tahun_sekarang = date.today().year
    context = {
        'daftar_bulan': list(enumerate(Periode.BULAN_LABEL))[1:],
        'daftar_tahun': range(tahun_sekarang - 2, tahun_sekarang + 2),
        'bulan_default': date.today().month,
        'tahun_default': tahun_sekarang,
    }
    return render(request, 'admin_panel/smart_proses_form.html', context)


@superuser_required
def smart_delete(request, periode_id):
    periode = get_object_or_404(Periode, pk=periode_id)

    if request.method == 'POST':
        with transaction.atomic():
            alt_ids = Alternatif.objects.filter(periode=periode).values_list('id', flat=True)
            Utility.objects.filter(penilaian__alternatif_id__in=alt_ids).delete()
            PerhitunganSmart.objects.filter(alternatif_id__in=alt_ids).delete()
            HasilSmart.objects.filter(alternatif_id__in=alt_ids).delete()

        messages.success(request, f"Hasil SMART untuk {periode} berhasil dihapus.")

    return redirect('smart_list')


@superuser_required
def hasil_smart_view(request, periode_id):
    periode = get_object_or_404(Periode, pk=periode_id)
    hasil = get_hasil_dari_db(periode_id=periode.id)
    context = {'periode': periode, 'hasil': hasil}
    return render(request, 'admin_panel/hasil_smart.html', context)


@superuser_required
def preview_smart(request, periode_id):
    periode = get_object_or_404(Periode, pk=periode_id)
    try:
        calc = SmartCalculator(periode_id=periode.id)
        hasil = calc.get_tabel()
    except ValueError as e:
        messages.error(request, str(e))
        return redirect('dashboard_admin')

    context = {'periode': periode, 'hasil': hasil, 'is_preview': True}
    return render(request, 'admin_panel/hasil_smart.html', context)


# ============================================================
# LAPORAN
# ============================================================
@superuser_required
def laporan_detail(request, periode_id):
    periode = get_object_or_404(Periode, pk=periode_id)
    hasil = get_hasil_dari_db(periode_id=periode.id)

    if not hasil:
        messages.warning(request, f"Belum ada hasil SMART untuk {periode}. Proses dulu perhitungannya.")
        return redirect('smart_list')

    hasil_matrix, hasil_ranking, daftar_kriteria, kode_terhitung = _susun_data_laporan(hasil)

    # Beri tahu admin kalau kriteria aktif sekarang sudah beda dari saat
    # SMART diproses (laporan tetap memakai kriteria saat perhitungan).
    kode_aktif = set(
        Kriteria.objects.filter(aktif=True).values_list('kode', flat=True)
    )
    if kode_aktif != kode_terhitung:
        messages.warning(
            request,
            f"Kriteria aktif saat ini berbeda dengan kriteria saat SMART {periode} "
            f"diproses. Laporan ini memakai kriteria saat perhitungan. "
            f"Proses ulang SMART jika ingin memakai kriteria terbaru."
        )

    context = {
        'periode': periode,
        'hasil_matrix': hasil_matrix,
        'hasil_ranking': hasil_ranking,
        'daftar_kriteria': daftar_kriteria,
    }
    return render(request, 'admin_panel/laporan_detail.html', context)


@superuser_required
def laporan_pdf(request, periode_id):
    periode = get_object_or_404(Periode, pk=periode_id)
    hasil = get_hasil_dari_db(periode_id=periode.id)

    if not hasil:
        messages.warning(request, f"Belum ada hasil SMART untuk {periode}.")
        return redirect('smart_list')

    hasil_matrix, hasil_ranking, daftar_kriteria, _ = _susun_data_laporan(hasil)

    html_string = render_to_string('admin_panel/laporan_pdf.html', {
        'periode': periode,
        'hasil_matrix': hasil_matrix,
        'hasil_ranking': hasil_ranking,
        'daftar_kriteria': daftar_kriteria,
    })

    result = io.BytesIO()

    try:
        pdf = pisa.pisaDocument(
            io.StringIO(html_string), result, link_callback=_link_callback
        )
    except Exception:
        logger.exception("Gagal generate PDF laporan periode %s", periode)
        pdf = None

    if pdf is None or pdf.err:
        messages.error(request, "Gagal generate PDF laporan.")
        return redirect('smart_detail', periode_id=periode.id)

    response = HttpResponse(result.getvalue(), content_type='application/pdf')
    response['Content-Disposition'] = f'inline; filename="laporan_smart_{periode.tahun}_{periode.bulan}.pdf"'
    return response