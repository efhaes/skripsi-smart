import re


KODE_KRITERIA_ABSENSI = 'C1'
KATA_KUNCI_KRITERIA_ABSENSI = ['hadir']  # cocok utk "Ketidakhadiran" & "Kehadiran"

FORMAT_RANGE_DIDUKUNG = '0, 1-2, 3-5, 6+, >6, >=6, <3, <=2'

# Variasi tanda hubung yang sering ikut ter-copy dari Word/Excel.
_TANDA_HUBUNG = str.maketrans({
    '–': '-',  # en dash
    '—': '-',  # em dash
    '−': '-',  # minus
    '‒': '-',  # figure dash
})


def is_kriteria_otomatis_absensi(kriteria):
    """
    True kalau nilai kriteria ini di-generate otomatis dari absensi.
    Cocok kalau kodenya KODE_KRITERIA_ABSENSI atau namanya memuat
    kata kunci (Kriteria belum punya flag khusus).
    """
    kode = str(kriteria.kode or '').strip().upper()
    if kode == KODE_KRITERIA_ABSENSI:
        return True

    nama_lower = str(kriteria.nama or '').lower()
    return any(kata in nama_lower for kata in KATA_KUNCI_KRITERIA_ABSENSI)


def _normalisasi(range_nilai):
    teks = str(range_nilai).strip().lower().translate(_TANDA_HUBUNG)
    teks = teks.replace('≥', '>=').replace('≤', '<=')  # >= <=
    teks = re.sub(r'\bhari\b', '', teks)
    return re.sub(r'\s+', ' ', teks).strip()


def parse_range_nilai(range_nilai):
    """
    Parsing field SubKriteria.range_nilai jadi (batas_bawah, batas_atas),
    keduanya inklusif. batas_atas None = tak terbatas ke atas.

    Format yang didukung (spasi dan kata "hari" diabaikan):
      "0"          -> (0, 0)
      "1-2"        -> (1, 2)      (juga "1 - 2", "1–2")
      "7+"         -> (7, None)
      "7 ke atas"  -> (7, None)
      ">6"         -> (7, None)
      ">=6"        -> (6, None)
      "<3"         -> (0, 2)
      "<=2"        -> (0, 2)

    Return None kalau kosong atau formatnya tidak dikenali.
    """
    if range_nilai is None:
        return None

    teks = _normalisasi(range_nilai)
    if not teks:
        return None

    # "N+" atau "N ke atas"
    cocok = re.fullmatch(r'(\d+) ?(?:\+|ke ?atas)', teks)
    if cocok:
        return (int(cocok.group(1)), None)

    # operator pembanding
    cocok = re.fullmatch(r'(>=|<=|>|<) ?(\d+)', teks)
    if cocok:
        operator, angka = cocok.group(1), int(cocok.group(2))
        if operator == '>=':
            return (angka, None)
        if operator == '>':
            return (angka + 1, None)
        if operator == '<=':
            return (0, angka)
        # operator == '<'
        return (0, angka - 1) if angka >= 1 else None

    # rentang "N-M"
    cocok = re.fullmatch(r'(\d+) ?- ?(\d+)', teks)
    if cocok:
        a, b = int(cocok.group(1)), int(cocok.group(2))
        return (min(a, b), max(a, b))

    # angka tunggal "N"
    cocok = re.fullmatch(r'(\d+)', teks)
    if cocok:
        angka = int(cocok.group(1))
        return (angka, angka)

    return None


def _batas(rentang):
    bawah, atas = rentang
    return bawah, (atas if atas is not None else float('inf'))


def validasi_range_subkriteria(kriteria, range_nilai, exclude_pk=None):
    """
    Validasi range_nilai sebuah sub kriteria SEBELUM disimpan.
    Return pesan error (str), atau None kalau valid.

    Hanya berlaku untuk kriteria yang nilainya otomatis dari absensi.
    Kriteria manual boleh memakai range_nilai sebagai keterangan bebas.
    """
    if not is_kriteria_otomatis_absensi(kriteria):
        return None

    if not range_nilai or not str(range_nilai).strip():
        return (
            'Range nilai wajib diisi untuk kriteria yang nilainya '
            'otomatis dari absensi.'
        )

    rentang = parse_range_nilai(range_nilai)
    if rentang is None:
        return (
            'Format range nilai tidak dikenali. '
            f'Contoh yang didukung: {FORMAT_RANGE_DIDUKUNG}.'
        )

    bawah, atas = _batas(rentang)

    for sub in kriteria.subkriteria.all():
        if exclude_pk is not None and sub.pk == exclude_pk:
            continue

        rentang_lain = parse_range_nilai(sub.range_nilai)
        if rentang_lain is None:
            continue

        bawah_lain, atas_lain = _batas(rentang_lain)
        if bawah <= atas_lain and bawah_lain <= atas:
            return (
                f'Range nilai tumpang tindih dengan sub kriteria '
                f'"{sub.nama}" ({sub.range_nilai}).'
            )

    return None


def cari_subkriteria_untuk_nilai(kriteria, nilai_cek):

    if nilai_cek is None:
        return None

    kandidat = []
    for sub in kriteria.subkriteria.all():
        rentang = parse_range_nilai(sub.range_nilai)
        if rentang is None:
            continue

        bawah, atas = _batas(rentang)
        if bawah <= nilai_cek <= atas:
            kandidat.append((bawah, sub.pk, sub))

    if not kandidat:
        return None

    kandidat.sort(key=lambda item: (item[0], item[1]))
    return kandidat[0][2]