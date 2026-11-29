# Kesiapan memindahkan database ke pusat data

## Keputusan yang sudah pasti
1. **Jangan** menaruh `labels.db` (SQLite) di folder jaringan/NAS yang dipakai banyak komputer: mode WAL dan penguncian
   file tidak andal di berbagai sistem file jaringan → risiko database rusak. Untuk banyak stasiun, pakai server database.
2. Seluruh akses database sudah terpusat di satu modul (`database.py`, 44 fungsi publik). Itulah titik penggantian:
   UI tidak menulis SQL. Fungsi yang sama dapat dipertahankan, hanya isinya yang berpindah ke server.

## Bagian yang spesifik SQLite dan harus ditulis ulang (hasil pemindaian kode)
| Konstruksi | Jumlah | Padanan di server (mis. PostgreSQL) |
|---|---|---|
| `BEGIN IMMEDIATE` (kunci tulis) | 2 | `SERIALIZABLE` atau `pg_advisory_xact_lock(hari, line)` agar penomoran tetap tanpa lubang/ganda |
| `PRAGMA` (foreign_keys, synchronous, integrity_check) | 13 | pengaturan server / `pg_amcheck`; hilang dari kode aplikasi |
| `INSERT OR IGNORE`, `ON CONFLICT` | 2 | `ON CONFLICT DO NOTHING/UPDATE` |
| `AUTOINCREMENT`, `COLLATE NOCASE` | 6 / 3 | `GENERATED ... AS IDENTITY`, `citext`/indeks `lower()` |
| `SUM(kondisi)` (boolean dijumlahkan) | 2 | `SUM(CASE WHEN ... THEN 1 ELSE 0 END)` |
| trigger `RAISE(ABORT)` | 4 | trigger PL/pgSQL atau hak akses tabel (tanpa DELETE/UPDATE) |
| `ALTER TABLE` / migrasi tabel | 4 | alat migrasi (mis. Alembic) |
| `LIKE` | 4 | `ILIKE` bila perlu tidak peka huruf |
| API `backup()` | 1 | `pg_dump` / replikasi |

## Hal yang berubah sifatnya saat ada banyak komputer
- **Jam**: tanggal produksi, shift, dan semua cap waktu kini dari jam tiap komputer (21 titik). Pindahkan ke jam server
  database, atau pastikan semua komputer disinkronkan (NTP) — satu komputer yang jamnya salah bisa membuat palet jatuh
  ke hari/shift yang salah.
- **Otorisasi**: pengecekan peran sudah dibaca ulang dari tabel pengguna pada setiap tindakan (aman terhadap sesi basi),
  tetapi fungsi baca (`list_users`, `list_audit`, `get_settings`) belum memeriksa peran, dan klien masih terhubung langsung
  ke database. Dengan database pusat, otorisasi harus dipindah ke lapisan layanan/API atau hak akses per peran di server.
- **Jaringan putus = produksi berhenti** bila semua pencetakan bergantung pada server. Putuskan kebijakannya sebelum
  pindah: antrean lokal (mencatat lalu sinkron ulang) atau stasiun tetap bisa mencetak dengan rentang nomor yang dipinjam.
- **Cadangan**: ganti dengan cadangan server terjadwal + uji pemulihan berkala.

## Cara menjaga mutu saat pindah
Rangkaian uji di `tests/` ditulis terhadap fungsi publik `database.py`, bukan terhadap SQLite. Setelah fungsi-fungsi itu
diarahkan ke server, jalankan ulang: uji aturan, hak akses, konkurensi, simulasi acak, dan migrasi data lama akan
langsung menunjukkan apakah perilaku bisnisnya tetap sama. Siapkan database uji terpisah di server.
