"""
Test QA untuk aplikasi SPK Penilaian Karyawan (rama_cipta_mandiri).

Jalankan:  python manage.py test rama_cipta_mandiri

Catatan: test hanya memakai NAMA URL dan model, jadi bisa jalan di project asli.
Test memakai template asli project, jadi error template juga akan ketahuan.
"""
import calendar
from datetime import date

from django.contrib.auth.models import User
from django.contrib.messages import get_messages
from django.db.models import ProtectedError
from django.test import TestCase
from django.urls import reverse

from rama_cipta_mandiri import models as m
from rama_cipta_mandiri.forms import PeriodeForm
from rama_cipta_mandiri.models import (
    Absensi, Alternatif, HasilSmart, Karyawan, Kriteria, PerhitunganSmart,
    Penilaian, Periode, SubKriteria, Utility,
)
from rama_cipta_mandiri.spk import SmartCalculator, get_hasil_dari_db
try:
    from rama_cipta_mandiri.spk.smart import get_predikat
except ImportError:      # kalau spk berupa satu file spk.py
    from rama_cipta_mandiri.spk import get_predikat
from rama_cipta_mandiri.views import absensi_matching as am


# ============================================================
# HELPER
# ============================================================
def hari_kerja(tahun, bulan):
    n = calendar.monthrange(tahun, bulan)[1]
    return [date(tahun, bulan, d) for d in range(1, n + 1)
            if date(tahun, bulan, d).weekday() < 5]


def semua_hari(tahun, bulan):
    n = calendar.monthrange(tahun, bulan)[1]
    return [date(tahun, bulan, d) for d in range(1, n + 1)]


def pesan(response):
    return [str(x) for x in get_messages(response.wsgi_request)]


class Dasar(TestCase):
    password = 'pw-rahasia-123'

    def login_admin(self):
        self.admin = User.objects.create_superuser('admin', password=self.password)
        self.client.force_login(self.admin)
        return self.admin

    def buat_karyawan(self, nama, aktif=True, akun=True):
        user = None
        if akun:
            user = User.objects.create_user(
                nama.lower().replace(' ', '_'), password=self.password)
        return Karyawan.objects.create(user=user, nama=nama, aktif=aktif)

    def isi_absensi(self, alternatif, tahun, bulan, tidak_hadir):
        """Hari kerja bulan itu: `tidak_hadir` hari pertama absen, sisanya hadir."""
        for i, tgl in enumerate(hari_kerja(tahun, bulan)):
            Absensi.objects.create(alternatif=alternatif, tanggal=tgl,
                                   status=(i >= tidak_hadir))

    def kriteria_absensi_dan_manual(self):
        """C1 (otomatis dari absensi) + C2 (manual)."""
        c1 = Kriteria.objects.create(kode='C1', nama='Ketidakhadiran', bobot=60,
                                     tipe='benefit', urutan=1)
        self.c1_sb = SubKriteria.objects.create(kriteria=c1, nama='Sangat Baik', range_nilai='0', nilai=5)
        self.c1_b = SubKriteria.objects.create(kriteria=c1, nama='Baik', range_nilai='1-2', nilai=4)
        self.c1_k = SubKriteria.objects.create(kriteria=c1, nama='Kurang', range_nilai='3+', nilai=2)
        c2 = Kriteria.objects.create(kode='C2', nama='Kedisiplinan', bobot=40,
                                     tipe='benefit', urutan=2)
        self.c2_a = SubKriteria.objects.create(kriteria=c2, nama='Sangat Disiplin', nilai=5)
        self.c2_b = SubKriteria.objects.create(kriteria=c2, nama='Cukup', nilai=3)
        self.c1, self.c2 = c1, c2
        return c1, c2


# ============================================================
# 1. PARSER RANGE NILAI
# ============================================================
class ParserRangeTest(TestCase):
    def test_format_dasar(self):
        self.assertEqual(am.parse_range_nilai('0'), (0, 0))
        self.assertEqual(am.parse_range_nilai('1-2'), (1, 2))
        self.assertEqual(am.parse_range_nilai('7+'), (7, None))
        self.assertEqual(am.parse_range_nilai('>6'), (7, None))

    def test_en_dash_hasil_copy_dari_word(self):
        self.assertEqual(am.parse_range_nilai('1–2'), (1, 2))

    def test_operator_pembanding(self):
        self.assertEqual(am.parse_range_nilai('>=6'), (6, None))
        self.assertEqual(am.parse_range_nilai('<3'), (0, 2))
        self.assertEqual(am.parse_range_nilai('<=2'), (0, 2))

    def test_tidak_dikenali_jadi_none(self):
        for teks in ('', None, 'abc', 'Sangat Baik', '1.5'):
            self.assertIsNone(am.parse_range_nilai(teks), teks)


# ============================================================
# 2. ABSENSI
# ============================================================
class AbsensiViewTest(Dasar):
    def setUp(self):
        self.login_admin()
        self.k1 = self.buat_karyawan('Ani')
        self.k2 = self.buat_karyawan('Budi')
        self.url = reverse('absensi_bulanan')

    def data_post(self, tahun=2026, bulan=3, sertakan_periode=True):
        data = {}
        if sertakan_periode:
            data.update({'bulan': bulan, 'tahun': tahun, 'page': 1})
        # Ani: semua hari dicentang (termasuk weekend, harus diabaikan)
        for tgl in semua_hari(tahun, bulan):
            data[f'absensi_{self.k1.id}_{tgl.isoformat()}'] = 'on'
        # Budi: hanya 3 hari kerja pertama
        for tgl in hari_kerja(tahun, bulan)[:3]:
            data[f'absensi_{self.k2.id}_{tgl.isoformat()}'] = 'on'
        return data

    def test_simpan_ke_bulan_dari_form_bukan_bulan_ini(self):
        r = self.client.post(self.url, self.data_post())
        self.assertEqual(r.status_code, 302)
        self.assertTrue(Periode.objects.filter(bulan=3, tahun=2026).exists())
        self.assertEqual(Periode.objects.count(), 1)
        for a in Absensi.objects.all():
            self.assertEqual((a.tanggal.year, a.tanggal.month), (2026, 3))

    def test_simpan_lewat_query_string_juga_diterima(self):
        data = self.data_post(sertakan_periode=False)
        r = self.client.post(self.url + '?bulan=3&tahun=2026', data)
        self.assertEqual(r.status_code, 302)
        self.assertTrue(Periode.objects.filter(bulan=3, tahun=2026).exists())

    def test_post_tanpa_bulan_tahun_ditolak_dan_tidak_menyimpan(self):
        r = self.client.post(self.url, self.data_post(sertakan_periode=False))
        self.assertEqual(r.status_code, 302)
        self.assertEqual(Periode.objects.count(), 0)
        self.assertEqual(Absensi.objects.count(), 0)
        self.assertTrue(pesan(r))

    def test_weekend_tidak_pernah_tersimpan(self):
        self.client.post(self.url, self.data_post())
        for a in Absensi.objects.all():
            self.assertLess(a.tanggal.weekday(), 5)
        alt = Alternatif.objects.get(karyawan=self.k1)
        self.assertEqual(alt.absensi.count(), len(hari_kerja(2026, 3)))

    def test_status_hadir_sesuai_centang(self):
        self.client.post(self.url, self.data_post())
        a1 = Alternatif.objects.get(karyawan=self.k1)
        a2 = Alternatif.objects.get(karyawan=self.k2)
        self.assertEqual(a1.absensi.filter(status=True).count(), len(hari_kerja(2026, 3)))
        self.assertEqual(a2.absensi.filter(status=True).count(), 3)

    def test_simpan_ulang_tidak_menggandakan_data(self):
        self.client.post(self.url, self.data_post())
        jumlah = Absensi.objects.count()
        self.client.post(self.url, self.data_post())
        self.assertEqual(Absensi.objects.count(), jumlah)
        self.assertEqual(Alternatif.objects.count(), 2)

    def test_get_tidak_membuat_data(self):
        r = self.client.get(self.url + '?bulan=5&tahun=2026')
        self.assertEqual(r.status_code, 200)
        self.assertEqual(Periode.objects.count(), 0)
        self.assertEqual(Alternatif.objects.count(), 0)

    def test_bulan_tidak_valid_ditolak(self):
        for q in ('?bulan=13&tahun=2026', '?bulan=abc&tahun=2026', '?bulan=3&tahun=1800'):
            r = self.client.get(self.url + q)
            self.assertEqual(r.status_code, 302, q)

    def test_karyawan_nonaktif_tidak_muncul(self):
        self.buat_karyawan('Cici', aktif=False)
        r = self.client.get(self.url + '?bulan=3&tahun=2026')
        nama = [row['karyawan'].nama for row in r.context['rows']]
        self.assertEqual(sorted(nama), ['Ani', 'Budi'])


class AbsensiBanyakKaryawanTest(Dasar):
    """
    Form absensi mengirim satu field per kotak yang dicentang. Django menolak
    request dengan > DATA_UPLOAD_MAX_NUMBER_FIELDS (default 1000) dengan
    status 400 dan TIDAK menyimpan apa pun. Pastikan batas di settings.py
    cukup untuk satu halaman penuh (KARYAWAN_PER_HALAMAN = 100 karyawan
    x hari kerja).
    """
    def test_simpan_satu_halaman_penuh_semua_hadir(self):
        self.login_admin()
        karyawan = [Karyawan.objects.create(nama=f'K{i:03d}') for i in range(100)]
        data = {'bulan': 3, 'tahun': 2026, 'page': 1}
        for k in karyawan:
            for tgl in hari_kerja(2026, 3):
                data[f'absensi_{k.id}_{tgl.isoformat()}'] = 'on'
        r = self.client.post(reverse('absensi_bulanan'), data)
        self.assertEqual(
            r.status_code, 302,
            'Simpan absensi ditolak. Naikkan DATA_UPLOAD_MAX_NUMBER_FIELDS di settings.py '
            '(mis. 10000) atau kecilkan KARYAWAN_PER_HALAMAN.')
        self.assertEqual(Absensi.objects.filter(status=True).count(),
                         100 * len(hari_kerja(2026, 3)))


# ============================================================
# 3. PENILAIAN
# ============================================================
class PenilaianViewTest(Dasar):
    def setUp(self):
        self.login_admin()
        self.kriteria_absensi_dan_manual()
        self.periode = Periode.objects.create(bulan=3, tahun=2026)
        self.k1 = self.buat_karyawan('Ani')
        self.k2 = self.buat_karyawan('Budi')
        self.alt1 = Alternatif.objects.create(periode=self.periode, karyawan=self.k1)
        self.alt2 = Alternatif.objects.create(periode=self.periode, karyawan=self.k2)
        self.isi_absensi(self.alt1, 2026, 3, tidak_hadir=0)   # -> Sangat Baik (5)
        self.isi_absensi(self.alt2, 2026, 3, tidak_hadir=2)   # -> Baik (4)
        self.url = reverse('penilaian_form_periode', args=[self.periode.id])

    def field(self, karyawan, kriteria):
        return f'nilai_{karyawan.id}_{kriteria.id}'

    def data_lengkap(self):
        return {
            'page': 1,
            self.field(self.k1, self.c2): self.c2_a.id,
            self.field(self.k2, self.c2): self.c2_b.id,
        }

    def test_simpan_sukses_dan_c1_otomatis_dari_absensi(self):
        r = self.client.post(self.url, self.data_lengkap())
        self.assertEqual(r.status_code, 302)
        self.assertEqual(Penilaian.objects.count(), 4)
        c1_k1 = Penilaian.objects.get(alternatif=self.alt1, kriteria=self.c1)
        c1_k2 = Penilaian.objects.get(alternatif=self.alt2, kriteria=self.c1)
        self.assertEqual(c1_k1.nilai_raw, 5)
        self.assertEqual(c1_k2.nilai_raw, 4)
        self.assertEqual(c1_k1.subkriteria_id, self.c1_sb.id)

    def test_validasi_gagal_tidak_menyimpan_apa_pun(self):
        data = self.data_lengkap()
        del data[self.field(self.k2, self.c2)]          # Budi belum diisi
        r = self.client.post(self.url, data)
        self.assertEqual(Penilaian.objects.count(), 0)
        self.assertTrue(any('belum diisi' in p for p in pesan(r)))

    def test_validasi_gagal_isian_admin_tidak_hilang(self):
        data = self.data_lengkap()
        del data[self.field(self.k2, self.c2)]
        r = self.client.post(self.url, data)
        # Harus dirender ulang (200), bukan redirect yang membuang isian.
        self.assertEqual(r.status_code, 200)
        sel = {}
        for row in r.context['rows']:
            for cell in row['cells']:
                if not cell['otomatis']:
                    sel[row['karyawan'].nama] = cell['selected_id']
        self.assertEqual(sel['Ani'], self.c2_a.id)
        self.assertIsNone(sel['Budi'])

    def test_c1_tanpa_data_absensi_ditolak(self):
        k3 = self.buat_karyawan('Cici')
        data = self.data_lengkap()
        data[self.field(k3, self.c2)] = self.c2_a.id
        r = self.client.post(self.url, data)
        self.assertEqual(Penilaian.objects.count(), 0)
        self.assertTrue(any('belum memiliki data absensi' in p for p in pesan(r)))

    def test_pilihan_tidak_valid_tidak_error_500(self):
        for nilai in ('abc', '99999', str(self.c1_sb.id)):   # nan, tidak ada, milik kriteria lain
            data = self.data_lengkap()
            data[self.field(self.k1, self.c2)] = nilai
            r = self.client.post(self.url, data)
            self.assertIn(r.status_code, (200, 302), nilai)
            self.assertEqual(Penilaian.objects.count(), 0, nilai)

    def test_deteksi_c1_tetap_jalan_walau_kode_diganti(self):
        self.c1.kode = 'K1'
        self.c1.save()
        r = self.client.post(self.url, self.data_lengkap())
        self.assertEqual(r.status_code, 302)
        self.assertEqual(Penilaian.objects.filter(kriteria=self.c1).count(), 2)

    def test_hasil_smart_lama_memicu_peringatan(self):
        self.client.post(self.url, self.data_lengkap())
        SmartCalculator(self.periode.id).hitung()
        r = self.client.post(self.url, self.data_lengkap())
        self.assertTrue(any('Proses ulang SMART' in p for p in pesan(r)))


# ============================================================
# 4. SUB KRITERIA (validasi range)
# ============================================================
class SubKriteriaFormTest(Dasar):
    def setUp(self):
        self.login_admin()
        self.kriteria_absensi_dan_manual()
        self.url = reverse('subkriteria_create')

    def test_range_tumpang_tindih_ditolak_untuk_kriteria_absensi(self):
        r = self.client.post(self.url, {'kriteria': self.c1.id, 'nama': 'Tengah',
                                        'range_nilai': '2-4', 'nilai': 3})
        self.assertEqual(r.status_code, 200)
        self.assertIn('range_nilai', r.context['form'].errors)
        self.assertEqual(SubKriteria.objects.filter(kriteria=self.c1).count(), 3)

    def test_range_format_asing_ditolak_untuk_kriteria_absensi(self):
        r = self.client.post(self.url, {'kriteria': self.c1.id, 'nama': 'X',
                                        'range_nilai': 'banyak', 'nilai': 1})
        self.assertEqual(r.status_code, 200)
        self.assertIn('range_nilai', r.context['form'].errors)

    def test_kriteria_manual_boleh_teks_bebas(self):
        r = self.client.post(self.url, {'kriteria': self.c2.id, 'nama': 'Lumayan',
                                        'range_nilai': 'catatan bebas', 'nilai': 2})
        self.assertEqual(r.status_code, 302)
        self.assertTrue(SubKriteria.objects.filter(nama='Lumayan').exists())

    def test_edit_diri_sendiri_tidak_dianggap_tumpang_tindih(self):
        url = reverse('subkriteria_update', args=[self.c1_b.id])
        r = self.client.post(url, {'kriteria': self.c1.id, 'nama': 'Baik',
                                   'range_nilai': '1-2', 'nilai': 4})
        self.assertEqual(r.status_code, 302)


# ============================================================
# 5. MESIN SMART
# ============================================================
class SmartBase(Dasar):
    def siapkan(self, tipe=('cost', 'benefit', 'benefit'), bobot=(40, 35, 25)):
        self.periode = Periode.objects.create(bulan=3, tahun=2026)
        self.kr = [
            Kriteria.objects.create(kode=f'K{i + 1}', nama=f'Kriteria {i + 1}', bobot=b,
                                    tipe=t, urutan=i + 1)
            for i, (t, b) in enumerate(zip(tipe, bobot))
        ]

    def tambah(self, nama, nilai, aktif=True):
        k = self.buat_karyawan(nama, aktif=aktif, akun=False)
        alt = Alternatif.objects.create(periode=self.periode, karyawan=k)
        for kr, v in zip(self.kr, nilai):
            Penilaian.objects.create(alternatif=alt, kriteria=kr, nilai_raw=v)
        return k, alt


class SmartCalculatorTest(SmartBase):
    """
    Data uji (dihitung manual):
      K1 cost 40%, K2 benefit 35%, K3 benefit 25%
      A=(4,80,70)  B=(2,90,60)  C=(0,70,90)
      utility K1 (cost, max4 min0): A=0   B=.5  C=1
      utility K2 (max90 min70)    : A=.5  B=1   C=0
      utility K3 (max90 min60)    : A=1/3 B=0   C=1
      total A=.35*.5+.25/3=.258333  B=.4*.5+.35=.55  C=.4+.25=.65
    """
    def setUp(self):
        self.siapkan()
        self.tambah('A', (4, 80, 70))
        self.tambah('B', (2, 90, 60))
        self.tambah('C', (0, 70, 90))

    def test_total_ranking_predikat_sesuai_hitungan_manual(self):
        hasil = {h['nama']: h for h in SmartCalculator(self.periode.id).hitung()}
        self.assertAlmostEqual(hasil['C']['total_nilai'], 0.65, places=5)
        self.assertAlmostEqual(hasil['B']['total_nilai'], 0.55, places=5)
        self.assertAlmostEqual(hasil['A']['total_nilai'], 0.258333, places=5)
        self.assertEqual([hasil[n]['ranking'] for n in 'CBA'], [1, 2, 3])
        self.assertEqual(hasil['C']['predikat'], 'Baik')
        self.assertEqual(hasil['B']['predikat'], 'Cukup')
        self.assertEqual(hasil['A']['predikat'], 'Kurang')

    def test_cost_dan_benefit_dinormalisasi_dengan_benar(self):
        SmartCalculator(self.periode.id).hitung()
        u = Utility.objects.get(penilaian__alternatif__karyawan__nama='A',
                                penilaian__kriteria=self.kr[0])
        self.assertEqual((u.nilai_utility, u.nilai_max, u.nilai_min), (0.0, 4, 0))
        u = Utility.objects.get(penilaian__alternatif__karyawan__nama='C',
                                penilaian__kriteria=self.kr[0])
        self.assertEqual(u.nilai_utility, 1.0)

    def test_data_tersimpan_lengkap(self):
        SmartCalculator(self.periode.id).hitung()
        self.assertEqual(Utility.objects.count(), 9)
        self.assertEqual(PerhitunganSmart.objects.count(), 9)
        self.assertEqual(HasilSmart.objects.count(), 3)

    def test_hitung_ulang_tidak_menggandakan(self):
        calc = SmartCalculator(self.periode.id)
        calc.hitung()
        calc.hitung()
        SmartCalculator(self.periode.id).hitung()
        self.assertEqual(Utility.objects.count(), 9)
        self.assertEqual(PerhitunganSmart.objects.count(), 9)
        self.assertEqual(HasilSmart.objects.count(), 3)

    def test_get_tabel_tidak_menyimpan(self):
        tabel = SmartCalculator(self.periode.id).get_tabel()
        self.assertEqual(len(tabel), 3)
        self.assertEqual(HasilSmart.objects.count(), 0)

    def test_hasil_dari_db_sama_dengan_hasil_hitung(self):
        hitung = SmartCalculator(self.periode.id).hitung()
        db = get_hasil_dari_db(self.periode.id)
        self.assertEqual([h['nama'] for h in hitung], [h['nama'] for h in db])
        self.assertEqual([h['ranking'] for h in hitung], [h['ranking'] for h in db])

    def test_urutan_detail_kriteria_dari_db_tetap(self):
        SmartCalculator(self.periode.id).hitung()
        for h in get_hasil_dari_db(self.periode.id):
            self.assertEqual([d['kriteria_kode'] for d in h['detail_kriteria']],
                             ['K1', 'K2', 'K3'])

    def test_bobot_bukan_100_ditolak(self):
        self.kr[2].bobot = 20
        self.kr[2].save()
        with self.assertRaises(ValueError) as ctx:
            SmartCalculator(self.periode.id).hitung()
        self.assertIn('100', str(ctx.exception))
        self.assertEqual(HasilSmart.objects.count(), 0)

    def test_penilaian_belum_lengkap_ditolak(self):
        Penilaian.objects.filter(kriteria=self.kr[1]).first().delete()
        with self.assertRaises(ValueError) as ctx:
            SmartCalculator(self.periode.id).hitung()
        self.assertIn('belum lengkap', str(ctx.exception))

    def test_periode_kosong_ditolak(self):
        kosong = Periode.objects.create(bulan=4, tahun=2026)
        with self.assertRaises(ValueError):
            SmartCalculator(kosong.id).hitung()

    def test_kriteria_nonaktif_tidak_ikut_dihitung(self):
        self.kr[2].aktif = False
        self.kr[2].bobot = 25
        self.kr[2].save()
        self.kr[0].bobot = 50
        self.kr[0].save()
        self.kr[1].bobot = 50
        self.kr[1].save()
        hasil = SmartCalculator(self.periode.id).hitung()
        self.assertEqual(len(hasil[0]['detail_kriteria']), 2)

    def test_batas_predikat(self):
        gp = get_predikat
        self.assertEqual(gp(1.0), 'Sangat Baik')
        self.assertEqual(gp(0.8), 'Sangat Baik')
        self.assertEqual(gp(0.6), 'Baik')
        self.assertEqual(gp(0.4), 'Cukup')
        self.assertEqual(gp(0.2), 'Kurang')
        self.assertEqual(gp(0.0), 'Sangat Kurang')


class SmartEdgeCaseTest(SmartBase):
    def test_nilai_sama_ranking_sama(self):
        self.siapkan(tipe=('benefit', 'benefit', 'benefit'))
        self.tambah('Xena', (1, 1, 1))
        self.tambah('Yudi', (1, 1, 1))
        self.tambah('Zaki', (0, 0, 0))
        hasil = SmartCalculator(self.periode.id).hitung()
        self.assertEqual([h['ranking'] for h in hasil], [1, 1, 3])
        self.assertEqual([h['nama'] for h in hasil][:2], ['Xena', 'Yudi'])

    def test_semua_nilai_sama_utility_penuh(self):
        self.siapkan()
        for n in ('A', 'B', 'C'):
            self.tambah(n, (3, 3, 3))
        hasil = SmartCalculator(self.periode.id).hitung()
        for h in hasil:
            self.assertAlmostEqual(h['total_nilai'], 1.0, places=5)
            self.assertEqual(h['predikat'], 'Sangat Baik')
            self.assertEqual(h['ranking'], 1)

    def test_satu_alternatif_saja(self):
        self.siapkan()
        self.tambah('Solo', (3, 4, 5))
        hasil = SmartCalculator(self.periode.id).hitung()
        self.assertEqual(len(hasil), 1)
        self.assertEqual(hasil[0]['ranking'], 1)

    def test_karyawan_nonaktif_tanpa_penilaian_tidak_memblokir(self):
        self.siapkan()
        self.tambah('A', (4, 80, 70))
        self.tambah('B', (2, 90, 60))
        k = self.buat_karyawan('Dono', aktif=False, akun=False)
        Alternatif.objects.create(periode=self.periode, karyawan=k)   # tanpa Penilaian
        hasil = SmartCalculator(self.periode.id).hitung()
        self.assertEqual(sorted(h['nama'] for h in hasil), ['A', 'B'])

    def test_karyawan_nonaktif_yang_sudah_dinilai_tetap_masuk_riwayat(self):
        self.siapkan()
        self.tambah('A', (4, 80, 70))
        self.tambah('B', (2, 90, 60))
        self.tambah('Eko', (0, 70, 90), aktif=False)     # dinilai, lalu dinonaktifkan
        hasil = SmartCalculator(self.periode.id).hitung()
        self.assertEqual(sorted(h['nama'] for h in hasil), ['A', 'B', 'Eko'])

    def test_karyawan_aktif_tanpa_penilaian_tetap_memblokir(self):
        self.siapkan()
        self.tambah('A', (4, 80, 70))
        k = self.buat_karyawan('Fani', aktif=True, akun=False)
        Alternatif.objects.create(periode=self.periode, karyawan=k)
        with self.assertRaises(ValueError):
            SmartCalculator(self.periode.id).hitung()


# ============================================================
# 6. VIEW SMART + LAPORAN
# ============================================================
class SmartViewLaporanTest(SmartBase):
    def setUp(self):
        self.login_admin()
        self.siapkan()
        self.tambah('A', (4, 80, 70))
        self.tambah('B', (2, 90, 60))
        self.tambah('C', (0, 70, 90))

    def proses(self):
        return self.client.post(reverse('smart_proses_form'),
                                {'bulan': 3, 'tahun': 2026})

    def test_proses_lewat_view(self):
        r = self.proses()
        self.assertRedirects(r, reverse('smart_detail', args=[self.periode.id]),
                             fetch_redirect_response=False)
        self.assertEqual(HasilSmart.objects.count(), 3)

    def test_proses_periode_tidak_ada(self):
        r = self.client.post(reverse('smart_proses_form'), {'bulan': 7, 'tahun': 2026})
        self.assertRedirects(r, reverse('absensi_bulanan'), fetch_redirect_response=False)

    def test_proses_bobot_salah_dilaporkan_ke_admin(self):
        self.kr[0].bobot = 10
        self.kr[0].save()
        r = self.proses()
        self.assertEqual(HasilSmart.objects.count(), 0)
        self.assertTrue(pesan(r))

    def test_laporan_tampil(self):
        self.proses()
        r = self.client.get(reverse('smart_detail', args=[self.periode.id]))
        self.assertEqual(r.status_code, 200)
        self.assertEqual(len(r.context['daftar_kriteria']), 3)
        self.assertEqual([h['nama'] for h in r.context['hasil_ranking']], ['C', 'B', 'A'])

    def test_laporan_lama_tetap_utuh_setelah_kriteria_dinonaktifkan(self):
        self.proses()
        self.kr[2].aktif = False
        self.kr[2].save()
        r = self.client.get(reverse('smart_detail', args=[self.periode.id]))
        self.assertEqual(r.status_code, 200)
        self.assertEqual(len(r.context['daftar_kriteria']), 3)
        for h in r.context['hasil_matrix']:
            self.assertNotIn(None, h['matrix'])
        self.assertTrue(any('berbeda' in p for p in pesan(r)))

    def test_laporan_tanpa_hasil_diarahkan_ke_daftar(self):
        r = self.client.get(reverse('smart_detail', args=[self.periode.id]))
        self.assertRedirects(r, reverse('smart_list'), fetch_redirect_response=False)

    def test_hapus_hasil_smart_hanya_lewat_post(self):
        self.proses()
        self.client.get(reverse('smart_delete', args=[self.periode.id]))
        self.assertEqual(HasilSmart.objects.count(), 3)
        self.client.post(reverse('smart_delete', args=[self.periode.id]))
        self.assertEqual(HasilSmart.objects.count(), 0)
        self.assertEqual(Penilaian.objects.count(), 9)      # penilaian tidak ikut terhapus


# ============================================================
# 7. LOGIN & HAK AKSES
# ============================================================
class LoginTest(Dasar):
    def setUp(self):
        self.url = reverse('login')

    def post_login(self, username):
        return self.client.post(self.url, {'username': username, 'password': self.password})

    def test_karyawan_aktif_masuk_ke_dashboard_karyawan(self):
        self.buat_karyawan('Ani')
        r = self.post_login('ani')
        self.assertRedirects(r, reverse('dashboard_karyawan'), fetch_redirect_response=False)

    def test_superuser_masuk_ke_dashboard_admin(self):
        User.objects.create_superuser('root', password=self.password)
        r = self.post_login('root')
        self.assertRedirects(r, reverse('dashboard_admin'), fetch_redirect_response=False)

    def test_password_salah(self):
        self.buat_karyawan('Ani')
        r = self.client.post(self.url, {'username': 'ani', 'password': 'salah'})
        self.assertEqual(r.status_code, 200)
        self.assertNotIn('_auth_user_id', self.client.session)

    def test_user_tanpa_profil_karyawan_ditolak(self):
        User.objects.create_user('tanpa', password=self.password)
        r = self.post_login('tanpa')
        self.assertEqual(r.status_code, 200)
        self.assertNotIn('_auth_user_id', self.client.session)

    def test_karyawan_nonaktif_tidak_bisa_login(self):
        k = self.buat_karyawan('Ani', aktif=False)   # akun masih is_active=True (data lama)
        self.assertTrue(k.user.is_active)
        r = self.post_login('ani')
        self.assertEqual(r.status_code, 200)
        self.assertNotIn('_auth_user_id', self.client.session)

    def test_akun_tanpa_profil_yang_sudah_login_tidak_membuat_redirect_loop(self):
        user = User.objects.create_user('tanpa', password=self.password)
        self.client.force_login(user)
        r1 = self.client.get(self.url)
        self.assertEqual(r1.status_code, 302)
        # Sesi sudah dikeluarkan, jadi akses berikutnya menampilkan form login.
        r2 = self.client.get(self.url)
        self.assertEqual(r2.status_code, 200)

    def test_logout_wajib_post(self):
        self.buat_karyawan('Ani')
        self.post_login('ani')
        r = self.client.get(reverse('logout'))
        self.assertEqual(r.status_code, 405)
        self.client.post(reverse('logout'))
        self.assertNotIn('_auth_user_id', self.client.session)


class HakAksesTest(Dasar):
    def test_anonim_diarahkan_ke_login(self):
        for nama in ('karyawan_list', 'absensi_bulanan', 'penilaian_list', 'smart_list'):
            r = self.client.get(reverse(nama))
            self.assertEqual(r.status_code, 302, nama)
            self.assertTrue(r['Location'].startswith(reverse('login') + '?next='),
                            f'{nama} -> {r["Location"]}. Set LOGIN_URL = "login" di settings.py')
        r = self.client.get(reverse('dashboard_karyawan'))
        self.assertEqual(r.status_code, 302)

    def test_karyawan_tidak_boleh_masuk_halaman_admin(self):
        k = self.buat_karyawan('Ani')
        self.client.force_login(k.user)
        for nama in ('dashboard_admin', 'karyawan_list', 'absensi_bulanan', 'kriteria_list'):
            self.assertEqual(self.client.get(reverse(nama)).status_code, 403, nama)

    def test_aksi_admin_lewat_post_juga_diblok_untuk_karyawan(self):
        k = self.buat_karyawan('Ani')
        self.client.force_login(k.user)
        r = self.client.post(reverse('karyawan_delete', args=[k.pk]))
        self.assertEqual(r.status_code, 403)
        k.refresh_from_db()
        self.assertTrue(k.aktif)

    def test_superuser_tidak_boleh_masuk_portal_karyawan(self):
        self.login_admin_user = User.objects.create_superuser('root', password=self.password)
        self.client.force_login(self.login_admin_user)
        self.assertEqual(self.client.get(reverse('dashboard_karyawan')).status_code, 403)

    def test_karyawan_aktif_bisa_buka_portal(self):
        k = self.buat_karyawan('Ani')
        self.client.force_login(k.user)
        for nama in ('dashboard_karyawan', 'riwayat_penilaian', 'absensi_saya'):
            self.assertEqual(self.client.get(reverse(nama)).status_code, 200, nama)

    def test_karyawan_nonaktif_dengan_sesi_lama_kehilangan_akses(self):
        k = self.buat_karyawan('Ani')
        self.client.force_login(k.user)
        Karyawan.objects.filter(pk=k.pk).update(aktif=False)   # akun login masih is_active=True
        self.assertEqual(self.client.get(reverse('dashboard_karyawan')).status_code, 403)

    def test_karyawan_tidak_bisa_lihat_detail_penilaian_orang_lain(self):
        a = self.buat_karyawan('Ani')
        b = self.buat_karyawan('Budi')
        p = Periode.objects.create(bulan=3, tahun=2026)
        alt_b = Alternatif.objects.create(periode=p, karyawan=b)
        self.client.force_login(a.user)
        r = self.client.get(reverse('detail_penilaian', args=[alt_b.id]))
        self.assertEqual(r.status_code, 404)


# ============================================================
# 8. KARYAWAN: TANPA HARD DELETE
# ============================================================
class KaryawanTanpaHardDeleteTest(Dasar):
    def setUp(self):
        self.login_admin()
        self.k = self.buat_karyawan('Ani')
        self.periode = Periode.objects.create(bulan=3, tahun=2026)
        self.alt = Alternatif.objects.create(periode=self.periode, karyawan=self.k)
        Absensi.objects.create(alternatif=self.alt, tanggal=date(2026, 3, 2), status=True)
        HasilSmart.objects.create(alternatif=self.alt, total_nilai=0.9, ranking=1, predikat='Baik')

    def assert_data_utuh(self):
        self.assertTrue(Karyawan.objects.filter(pk=self.k.pk).exists())
        self.assertTrue(User.objects.filter(pk=self.k.user_id).exists())
        self.assertEqual(Alternatif.objects.count(), 1)
        self.assertEqual(Absensi.objects.count(), 1)
        self.assertEqual(HasilSmart.objects.count(), 1)

    def test_model_delete_diblok(self):
        with self.assertRaises(ProtectedError):
            self.k.delete()
        self.assert_data_utuh()

    def test_queryset_delete_diblok(self):
        with self.assertRaises(ProtectedError):
            Karyawan.objects.filter(pk=self.k.pk).delete()
        with self.assertRaises(ProtectedError):
            Karyawan.objects.all().delete()
        self.assert_data_utuh()

    def test_hapus_akun_user_tidak_menghapus_riwayat(self):
        with self.assertRaises(ProtectedError):
            self.k.user.delete()
        self.assert_data_utuh()

    def test_view_hapus_hanya_menonaktifkan(self):
        r = self.client.post(reverse('karyawan_delete', args=[self.k.pk]))
        self.assertEqual(r.status_code, 302)
        self.k.refresh_from_db()
        self.k.user.refresh_from_db()
        self.assertFalse(self.k.aktif)
        self.assertFalse(self.k.user.is_active)
        self.assert_data_utuh()

    def test_view_hapus_lewat_get_tidak_mengubah_apa_pun(self):
        self.client.get(reverse('karyawan_delete', args=[self.k.pk]))
        self.k.refresh_from_db()
        self.assertTrue(self.k.aktif)

    def test_view_hapus_karyawan_tanpa_riwayat_juga_hanya_nonaktif(self):
        baru = self.buat_karyawan('Baru')
        self.client.post(reverse('karyawan_delete', args=[baru.pk]))
        baru.refresh_from_db()
        self.assertFalse(baru.aktif)

    def test_akun_superuser_tidak_ikut_dinonaktifkan(self):
        su = User.objects.create_superuser('boss', password=self.password)
        ks = Karyawan.objects.create(user=su, nama='Boss')
        self.client.post(reverse('karyawan_delete', args=[ks.pk]))
        su.refresh_from_db()
        self.assertTrue(su.is_active)

    def form(self, **ekstra):
        data = {'nama': 'Ani', 'jabatan': '', 'tanggal_masuk': '',
                'username': self.k.user.username, 'password': ''}
        data.update(ekstra)
        return data

    def test_edit_hilangkan_centang_aktif_menonaktifkan_akun(self):
        r = self.client.post(reverse('karyawan_update', args=[self.k.pk]), self.form())
        self.assertEqual(r.status_code, 302)
        self.k.refresh_from_db()
        self.k.user.refresh_from_db()
        self.assertFalse(self.k.aktif)
        self.assertFalse(self.k.user.is_active)

    def test_edit_centang_aktif_lagi_mengaktifkan_akun(self):
        self.client.post(reverse('karyawan_update', args=[self.k.pk]), self.form())
        self.client.post(reverse('karyawan_update', args=[self.k.pk]), self.form(aktif='on'))
        self.k.refresh_from_db()
        self.k.user.refresh_from_db()
        self.assertTrue(self.k.aktif)
        self.assertTrue(self.k.user.is_active)

    def test_edit_biasa_tidak_menghidupkan_akun_yang_sengaja_dimatikan(self):
        self.k.user.is_active = False
        self.k.user.save()
        self.client.post(reverse('karyawan_update', args=[self.k.pk]),
                         self.form(aktif='on', nama='Ani Baru'))
        self.k.user.refresh_from_db()
        self.assertFalse(self.k.user.is_active)

    def test_buat_karyawan_nonaktif_dengan_akun_membuat_akun_nonaktif(self):
        r = self.client.post(reverse('karyawan_create'), {
            'nama': 'Baru', 'jabatan': '', 'tanggal_masuk': '',
            'username': 'baru', 'password': 'pw-baru-12345'})
        self.assertEqual(r.status_code, 302)
        baru = Karyawan.objects.get(nama='Baru')
        self.assertFalse(baru.aktif)
        self.assertFalse(baru.user.is_active)

    def test_buat_karyawan_username_kembar_ditolak(self):
        r = self.client.post(reverse('karyawan_create'), {
            'nama': 'Dobel', 'jabatan': '', 'tanggal_masuk': '', 'aktif': 'on',
            'username': self.k.user.username, 'password': 'pw-baru-12345'})
        self.assertEqual(r.status_code, 200)
        self.assertFalse(Karyawan.objects.filter(nama='Dobel').exists())

    def test_alternatif_karyawan_tidak_bisa_terhapus_lewat_cascade(self):
        with self.assertRaises(ProtectedError):
            self.k.alternatif_set.all().first().karyawan.delete()
        self.assert_data_utuh()

    def test_hapus_periode_tidak_menghapus_karyawan(self):
        self.periode.delete()
        self.assertTrue(Karyawan.objects.filter(pk=self.k.pk).exists())


# ============================================================
# 9. KRITERIA
# ============================================================
class KriteriaTest(Dasar):
    def setUp(self):
        self.login_admin()

    def data(self, **ekstra):
        d = {'kode': 'C1', 'nama': 'Ketidakhadiran', 'bobot': '60', 'tipe': 'benefit',
             'urutan': 1, 'aktif': 'on'}
        d.update(ekstra)
        return d

    def test_total_bobot_aktif_tidak_boleh_lebih_dari_100(self):
        self.client.post(reverse('kriteria_create'), self.data())
        r = self.client.post(reverse('kriteria_create'),
                             self.data(kode='C2', nama='Lain', bobot='50'))
        self.assertEqual(r.status_code, 200)
        self.assertEqual(Kriteria.objects.count(), 1)

    def test_kriteria_yang_sudah_dinilai_tidak_bisa_dihapus(self):
        c = Kriteria.objects.create(kode='C1', nama='X', bobot=100, tipe='benefit')
        k = self.buat_karyawan('Ani', akun=False)
        p = Periode.objects.create(bulan=3, tahun=2026)
        alt = Alternatif.objects.create(periode=p, karyawan=k)
        Penilaian.objects.create(alternatif=alt, kriteria=c, nilai_raw=1)
        self.client.post(reverse('kriteria_delete', args=[c.pk]))
        self.assertTrue(Kriteria.objects.filter(pk=c.pk).exists())

    def test_sub_kriteria_yang_dipakai_tidak_bisa_dihapus(self):
        c = Kriteria.objects.create(kode='C1', nama='X', bobot=100, tipe='benefit')
        sub = SubKriteria.objects.create(kriteria=c, nama='S', nilai=3)
        k = self.buat_karyawan('Ani', akun=False)
        p = Periode.objects.create(bulan=3, tahun=2026)
        alt = Alternatif.objects.create(periode=p, karyawan=k)
        Penilaian.objects.create(alternatif=alt, kriteria=c, subkriteria=sub, nilai_raw=3)
        self.client.post(reverse('subkriteria_delete', args=[sub.pk]))
        self.assertTrue(SubKriteria.objects.filter(pk=sub.pk).exists())

    def test_hapus_hanya_lewat_post(self):
        c = Kriteria.objects.create(kode='C1', nama='X', bobot=100, tipe='benefit')
        self.client.get(reverse('kriteria_delete', args=[c.pk]))
        self.assertTrue(Kriteria.objects.filter(pk=c.pk).exists())


# ============================================================
# 10. FORM PERIODE
# ============================================================
class PeriodeFormTest(TestCase):
    def test_nilai_valid(self):
        self.assertTrue(PeriodeForm({'bulan': 3, 'tahun': 2026}).is_valid())
        self.assertTrue(PeriodeForm({'bulan': 12, 'tahun': 2100}).is_valid())

    def test_bulan_dan_tahun_di_luar_rentang_ditolak(self):
        for bulan, tahun in [(0, 2026), (13, 2026), (-1, 2026), (1, 0),
                             (1, 1999), (1, 2101), (1, -5)]:
            self.assertFalse(PeriodeForm({'bulan': bulan, 'tahun': tahun}).is_valid(),
                             f'bulan={bulan} tahun={tahun} seharusnya ditolak')

    def test_periode_kembar_ditolak(self):
        Periode.objects.create(bulan=3, tahun=2026)
        form = PeriodeForm({'bulan': 3, 'tahun': 2026})
        self.assertFalse(form.is_valid())
        self.assertIn('tahun', form.errors)

    def test_edit_periode_sendiri_bukan_kembar(self):
        p = Periode.objects.create(bulan=3, tahun=2026)
        self.assertTrue(PeriodeForm({'bulan': 3, 'tahun': 2026}, instance=p).is_valid())