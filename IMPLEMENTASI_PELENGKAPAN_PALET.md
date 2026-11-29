# Implementasi pelengkapan palet pada shift yang sama

## Perubahan

1. `database.py`
   - `preview_numbering()` kini mengarahkan pratinjau ke palet fisik yang masih parsial, baik identitas produksi sama maupun berubah.
   - `create_pallet_record()` mengizinkan pencetakan tambahan pada shift yang sama ke palet parsial.
   - Segmen baru tetap menyimpan produk, kode produksi, Exp. date, rentang karton, shift, group, dan operator.
   - Jumlah cetak dibatasi oleh sisa kapasitas yang ditentukan dari produk pembuka palet (`pallet_records.product_name`).
   - Jika identitas sama, aktivitas dicatat sebagai `PALET_LENGKAPI_SHIFT_SAMA`; jika identitas berubah, dicatat sebagai `IDENTITAS_PRODUK_BERUBAH`.
   - Jika palet berasal dari shift sebelumnya, proses cetak biasa tetap ditolak dan harus melalui `Lanjutkan Palet`.

2. `ui/production_page.py`
   - Operator dapat melengkapi palet parsial pada shift yang sama melalui tombol cetak biasa.
   - Konfirmasi perubahan identitas tetap muncul.
   - Informasi palet terbuka menampilkan rentang karton, identitas tiap segmen, shift, serta kapasitas awal.
   - Mekanisme `Lanjutkan Palet` untuk shift berikutnya dan pencocokan jam tidak diubah.

3. Pengujian
   - Ditambahkan tes pelengkapan berulang dengan identitas yang sama dan identitas yang berubah.
   - Ditambahkan tes batas sisa kapasitas produk awal.
   - Ditambahkan tes bahwa perubahan identitas tidak melewati alur lanjutan shift.
   - Checklist UAT diperbarui.

## Contoh

Produk awal LADAKU memiliki kapasitas 150 karton:

- Cetak pertama: karton 1-100, LADAKU/K001.
- Identitas berubah: cetak karton 101-125, WAFER/K002.
- Cetak berikutnya: karton 126-150, WAFER/K002.

Semua tetap berada pada PALET 001. Cetak lebih dari sisa 25 karton ditolak. Palet berikutnya dimulai pada PALET 002 dan karton 151.

## Hasil verifikasi

- 52 tes terpilih: lulus.
- Uji concurrency/crash: 8 tes lulus.
- Uji backup/logging: 8 tes lulus.
- Uji security: 24 tes lulus.
- Simulasi acak terbatas: 1 seed x 120 operasi, lulus.
- `compileall`: lulus.
- Uji performa volume 39.420 palet: 5 dari 6 tes lulus. Satu tes performa yang sudah ada gagal pada `list_pallets + filter shift & status` (6,59 detik; batas 1,5 detik). Kegagalan ini terkait query/filter performa dan bukan tes fungsional pelengkapan palet; perlu optimasi terpisah.
- Simulasi penuh 30 seed x 300 operasi belum selesai dalam batas waktu eksekusi yang tersedia.

## Penerapan

1. Tutup aplikasi.
2. Backup database produksi.
3. Ekstrak ZIP ini ke folder project baru.
4. Uji dahulu menggunakan salinan database.
5. Pastikan skenario UAT pada `tests/UAT_CHECKLIST.md` lulus sebelum dipakai di produksi.
