# Clipper

Tempel link livestream YouTube (yang sudah selesai) → AI memilih momen terbaik → keluar clip MP4 9:16 siap upload ke TikTok/Shorts/Reels.

## Fitur

- **Pemilihan momen:** AI membaca tiga sinyal sekaligus, lalu mengusulkan momen:
  - caption YouTube;
  - **reaksi live chat** (kapan penonton ramai dan tertawa);
  - **momen paling keras di audio** (teriakan, tawa, aksi game).

  Setelah itu **editor AI kedua** menilai tiap usulan seperti penonton TikTok yang sedang scroll: apakah 2–3 detik pertamanya bikin berhenti, apakah ada payoff-nya, dan apakah orang yang tidak menonton stream-nya tetap paham? Momen lemah dibuang dan potongannya dirapatkan. Kalau editor menolak semuanya, daftar usulan tetap ditampilkan supaya kamu bisa memilih sendiri tanpa mengulang analisis. Kamu juga bisa memberi instruksi tambahan (mis. "momen lucu saja").
- **Belajar dari selera kamu:** beri 👍/👎 pada clip yang sudah jadi. Penilaian itu ikut dibaca AI saat memilih momen di job berikutnya.
- **Teaser pembuka:** clip dibuka dengan 1–4 detik paling heboh (teriakan, kill, reaksi kaget), lalu ada kilatan putih dan clip diputar dari awal. AI tidak memakai teaser kalau itu akan membocorkan punchline lelucon.
- **Teks hook di layar** (3–7 kata, tetap jelas walau suara dimatikan), terpisah dari judul YouTube Shorts dan caption TikTok.
- **Tempo lebih rapat:** jeda hening tanpa ucapan dipotong otomatis. Suara game yang keras tidak ikut dipotong.
- **Audio rata:** volume dinormalkan ke standar platform (-14 LUFS), jadi clip tidak terlalu pelan atau pecah.
- **Caption siap posting:** baris pertama yang memancing klik, satu pertanyaan untuk memancing komentar (tanpa umpan seperti "komen YA"), 3–5 hashtag spesifik (tanpa #fyp), dan kredit `cr: <streamer> (link ke detik momennya)`.
- **Pilih sendiri (opsional):** AI menyiapkan daftar kandidat. Kamu bisa preview tiap momen di YouTube, mengubah jam mulai/selesai, lalu me-render yang dicentang. Setelah job selesai, kandidat lain tetap bisa di-render kapan saja.
- **Potongan rapi:** awal dan akhir clip digeser otomatis ke batas kalimat, jadi tidak ada kata yang terpotong.
- **Subtitle akurat:** teksnya dari caption YouTube (lebih akurat daripada Whisper di CPU) dengan timing per kata, lalu ejaan dan tanda bacanya dirapikan AI. AI juga menandai kata kunci (punchline, angka, nama, teriakan) dengan warna hijau dan ukuran sedikit lebih besar, dan tiap baris muncul dengan animasi "pop". Ukuran, warna, posisi, kata per baris, dan huruf besar bisa diatur.
- **Framing otomatis sesuai isi video:**
  - *Stream game dengan facecam* → layout gaming: facecam besar di atas, **layar game utuh** (16:9, tidak dipotong) di bawah, judul dan subtitle di area sendiri.
  - *Satu orang bicara* → mengikuti wajahnya.
  - *Banyak orang, atau gameplay tanpa facecam* → video utuh + latar blur.

  Mode bisa dipilih manual. Judul juga bisa ditampilkan di atas video.
- **Edit teks:** sebelum render, judul, teks hook di video, dan caption tiap kandidat bisa diubah ("Ubah judul, teks di video & caption"). Setelah render, judul dan caption untuk diposting masih bisa diubah, dan file `.txt` di Drive ikut diperbarui. Hook tidak bisa diubah lagi karena sudah terbakar di video.
- **Pantau channel:** di menu Pengaturan, masukkan link channel (maks 10). Saat stream baru selesai, Clipper menunggu sekitar 3 jam sampai caption YouTube siap (atau 10 menit kalau Groq API key diisi), lalu AI memilih momennya dan job berhenti di "Menunggu pilihanmu". Kredit AI hanya terpakai untuk analisis sampai kamu klik Render. Stream yang sudah ada sebelum channel ditambahkan tidak diproses.
- **Pesan error yang jelas:** kalau YouTube memblokir server, video dibatasi umur atau khusus member, atau API key salah, status job menyebut langkah perbaikannya.
- **Riwayat** semua job dengan preview, download, salin caption, batalkan, jalankan ulang, dan hapus.
- **Google Drive:** clip + file caption `.txt` di-upload otomatis, dan file di server langsung dihapus.
- **Menu Pengaturan** (ikon roda gigi): tema gelap/terang/ikuti sistem dan bahasa Indonesia/English (per browser), lalu untuk seluruh tim: API key, alamat API dan model Claude, API key Groq (transkripsi cepat Whisper), folder Google Drive, lama simpan video, upload cookies.txt, dan channel yang dipantau.

## Di mana clip disimpan?

- **Google Drive terhubung (disarankan):** di folder `Clipper/<tanggal> <judul video> [id]/` di Drive. Di server hanya tersisa thumbnail dan data kecil (beberapa KB per clip). Video hanya ada di server sementara selama diproses. Kalau upload gagal, clip tetap disimpan di server (tidak dihapus otomatis) sampai kamu klik **Pindahkan ke Google Drive**.
- **Belum terhubung:** di `jobs/<id>/clip_N.mp4` dalam folder aplikasi. Video dihapus otomatis setelah `KEEP_DAYS` hari (default 3), tapi riwayatnya tetap ada.

## Jalankan di PC (Windows)

Butuh Python 3.10+, ffmpeg, dan Node.js (atau Deno) di PATH. yt-dlp memakai Node/Deno untuk menjawab tantangan JavaScript YouTube; tanpa itu download sangat lambat atau gagal.

```powershell
pip install -r requirements.txt
```

Salin `.env.example` menjadi `.env`, lalu isi `ANTHROPIC_API_KEY` (dan `ANTHROPIC_BASE_URL` kalau memakai proxy). Setelah itu:

```powershell
python -m uvicorn app:app --port 8000
```

Buka http://localhost:8000.

## Sambungkan Google Drive (sekali saja)

Akun Google gratis memberi 15 GB, cukup untuk sekitar 750–1500 clip.

1. Buat akun Gmail baru di https://accounts.google.com/signup (atau pakai akun yang sudah ada).
2. Install rclone:
   ```powershell
   winget install Rclone.Rclone
   ```
3. Hubungkan Drive. Browser akan terbuka; login dengan akun Google tadi lalu klik Izinkan. `drive.file` artinya aplikasi hanya bisa melihat file yang ia upload sendiri, bukan isi Drive kamu yang lain.
   ```powershell
   rclone config create gdrive drive scope=drive.file
   ```
4. Pastikan `.env` berisi `DRIVE_REMOTE=gdrive:Clipper`, lalu restart aplikasi. Di bawah kolom link akan muncul "Clip disimpan di Google Drive". Kalau rclone baru di-install dan aplikasi belum menemukannya, isi `RCLONE=` dengan path lengkap `rclone.exe`.

Aplikasi membuat link "siapa saja yang punya link bisa melihat" untuk tiap clip supaya preview di web tetap jalan. Job lama yang videonya masih di server punya tombol **Pindahkan ke Google Drive**.

**Penting: buat client ID sendiri.** Kunci login bawaan rclone sedang dipensiunkan Google dan akan berhenti berfungsi selama 2026. Kalau upload tiba-tiba gagal ("rclone gagal"), atau sebelum itu terjadi:

1. Buka https://console.cloud.google.com (login dengan akun Google yang sama), lalu buat project baru, mis. "Clipper".
2. **APIs & Services → Library** → cari "Google Drive API" → **Enable**.
3. **OAuth consent screen**: pilih External, isi nama aplikasi dan email, tambahkan scope `.../auth/drive.file`, lalu klik **Publish app**. Tanpa publish, login kedaluwarsa setiap 7 hari.
4. **Credentials → Create credentials → OAuth client ID** → tipe **Desktop app** → salin Client ID dan Client secret.
5. Masukkan ke rclone, lalu login ulang lewat browser:
   ```powershell
   rclone config update gdrive client_id=ISI_CLIENT_ID client_secret=ISI_CLIENT_SECRET
   ```
   ```powershell
   rclone config reconnect gdrive:
   ```

**Di VPS:** setelah langkah 3 di PC, jalankan `rclone config file` untuk melihat lokasi file konfigurasinya, lalu salin file itu ke VPS di `/root/.config/rclone/rclone.conf` (service di bawah berjalan sebagai root).

## Jalankan di VPS (Ubuntu, 4 GB / 2 core, tanpa GPU)

```bash
sudo apt install -y python3-venv ffmpeg rclone unzip
curl -fsSL https://deno.land/install.sh | sudo DENO_INSTALL=/usr/local sh   # JS runtime untuk yt-dlp
# salin folder ini ke /opt/clipper (scp/git), lalu:
cd /opt/clipper && python3 -m venv .venv && .venv/bin/pip install -r requirements.txt
cp .env.example .env && nano .env   # isi API key, APP_PASSWORD, DRIVE_REMOTE, COOKIES_FILE
```

`/etc/systemd/system/clipper.service`:

```ini
[Unit]
Description=Clipper
After=network.target

[Service]
WorkingDirectory=/opt/clipper
ExecStart=/opt/clipper/.venv/bin/uvicorn app:app --host 127.0.0.1 --port 8000
Restart=always

[Install]
WantedBy=multi-user.target
```

```bash
sudo systemctl daemon-reload && sudo systemctl enable --now clipper
```

- **Buka lewat jalur terenkripsi, bukan `http://IP-VPS:8000`.** Tanpa HTTPS, password terkirim sebagai teks biasa dan bisa dibaca orang di jaringan yang sama (Wi-Fi publik, dll). Karena itu aplikasinya hanya mendengarkan di `127.0.0.1`. Pilih salah satu:
  - **Tunnel SSH (tanpa domain):** di PC jalankan `ssh -N -L 8000:127.0.0.1:8000 root@IP-VPS`, lalu buka http://localhost:8000.
  - **HTTPS (punya domain, bisa dibuka dari HP):** arahkan domain ke IP VPS, lalu `sudo apt install -y caddy` (Ubuntu 24.04+; di 22.04 tambahkan dulu repo resmi Caddy, lihat caddyserver.com/docs/install). Ganti isi `/etc/caddy/Caddyfile` dengan tiga baris ini, lalu `sudo systemctl reload caddy`. Caddy mengurus sertifikat HTTPS otomatis.
    ```
    clip.domainmu.com {
        reverse_proxy 127.0.0.1:8000
    }
    ```
- **`APP_PASSWORD` tetap wajib di VPS.** Kalau kosong, siapa pun yang bisa membuka web bisa memakai kredit API kamu. Browser akan meminta login (username bebas).
- **YouTube sering memblokir IP VPS** ("Sign in to confirm you're not a bot"). Export `cookies.txt` dari browser yang sudah login YouTube (ekstensi "Get cookies.txt LOCALLY"), lalu upload di menu Pengaturan > Cookies YouTube (atau isi `COOKIES_FILE`). Kalau tetap diblokir, jalankan di PC saja.

## Pengaturan `.env`

Nilai yang diisi di menu Pengaturan disimpan di `jobs/_config.json` dan mengalahkan `.env`. Kosongkan kolomnya untuk kembali memakai nilai `.env`. API key tidak pernah dikirim balik ke browser. Siapa pun yang tahu `APP_PASSWORD` bisa mengubah pengaturan ini, termasuk alamat API (ke sana API key dikirim).

| Variabel | Default | Fungsi |
|---|---|---|
| `ANTHROPIC_API_KEY` | — | Wajib. |
| `ANTHROPIC_BASE_URL` | API resmi | Isi kalau memakai proxy, mis. `https://proxy.contoh.com`. |
| `CLAUDE_MODEL` | `claude-opus-5-5` | Model untuk memilih momen dan merapikan subtitle. |
| `APP_PASSWORD` | kosong (tanpa login) | Basic auth untuk web. |
| `DRIVE_REMOTE` | kosong (tanpa Drive) | Tujuan rclone, mis. `gdrive:Clipper`. |
| `RCLONE` | `rclone` | Path lengkap ke rclone kalau tidak ada di PATH aplikasi. |
| `COOKIES_FILE` | — | cookies.txt untuk yt-dlp. |
| `KEEP_DAYS` | `3` | Video di server dihapus setelah sekian hari. Riwayat, thumbnail, dan caption tetap disimpan. |
| `GROQ_API_KEY` | — | Opsional. Transkripsi cepat lewat Groq Whisper (`whisper-large-v3-turbo`) saat video belum punya caption YouTube (tidak dibatasi 2 jam; pantau channel juga hanya menunggu 10 menit). |
| `WHISPER_MODEL` | `small` | Hanya dipakai untuk video tanpa caption YouTube saat `GROQ_API_KEY` kosong (lambat di CPU). Video tanpa caption yang lebih dari 2 jam ditolak supaya RAM server tidak habis. |
| `JOBS_DIR` | `./jobs` | Lokasi data. |

## Tes

```powershell
pip install pytest
```

```powershell
python -m pytest -q
```

## Struktur

```
app.py            FastAPI: halaman, API job, pengaturan, cookies, login
jobs.py           Siklus job: simpan job.json, antre, batal, hapus (satu kunci untuk semua)
pipeline.py       Orkestrator job, pengaturan/cookies, yt-dlp, upload Drive, pantau channel
signals.py        Parsing caption YouTube, analisis live chat & puncak audio, timeline
ai_select.py      Skema & prompt Claude untuk pemilihan clip, review editor, dan perbaikan subtitle
subtitles.py      Potongan rapi (sentence snapping), pemotongan jeda hening, dan subtitle .ass
framing.py        Deteksi wajah/facecam OpenCV, crop 9:16, dan render ffmpeg
static/           Antarmuka web (index.html, app.css, app.js) dan font Barlow Condensed
tests/            Test pytest
.env.example      Contoh konfigurasi; salin ke .env
LICENSE           Lisensi hak cipta
```

Data job, pengaturan dari halaman Pengaturan, dan cookies tersimpan di `jobs/` (tidak ikut ke git).

## Lisensi

Hak cipta dilindungi. Kode ini boleh dilihat, tetapi tidak boleh dipakai ulang, diubah, atau disebarkan tanpa izin pemilik.
