-- db/seed.sql — Module 23: Data Operasional MathAI (PostgreSQL 16)

CREATE TABLE akun_siswa (
    id SERIAL PRIMARY KEY,
    siswa_id VARCHAR(12) UNIQUE NOT NULL,
    username VARCHAR(100) UNIQUE NOT NULL,
    kelas VARCHAR(10) NOT NULL CHECK (kelas IN ('Kelas 10', 'Kelas 11', 'Kelas 12')),
    email VARCHAR(150) UNIQUE NOT NULL,
    password_hash VARCHAR(255) NOT NULL
);

CREATE TABLE riwayat_chat_siswa (
    id SERIAL PRIMARY KEY,
    siswa_id VARCHAR(12) NOT NULL REFERENCES akun_siswa(siswa_id),
    username VARCHAR(100) NOT NULL,
    kelas VARCHAR(10) NOT NULL CHECK (kelas IN ('Kelas 10', 'Kelas 11', 'Kelas 12')),
    bab VARCHAR(100) NOT NULL,
    ringkasan_pertanyaan TEXT NOT NULL,
    created_at DATE NOT NULL DEFAULT CURRENT_DATE
);

-- Seed awal minimal (2 baris akun_siswa + 1 baris riwayat_chat_siswa) sesuai Module 23
-- Password dev di-hash menggunakan bcrypt (bukan plaintext)
INSERT INTO akun_siswa (siswa_id, username, kelas, email, password_hash) VALUES
('S-00101', 'budi_s', 'Kelas 10', 'budi@mathai.local', '$2b$12$9Mbycmu.AFHxNBk200yNSOZ66cdnK7THXvsl.jAcfYbUGGFya0UMe'),
('S-00102', 'siti_r', 'Kelas 11', 'siti@mathai.local', '$2b$12$uWARM2bU15gEiqNJtysR6uKnMR/ESSQV9BFmFLhVRUFM/yQKNdUIu');

INSERT INTO riwayat_chat_siswa (siswa_id, username, kelas, bab, ringkasan_pertanyaan) VALUES
('S-00102', 'siti_r', 'Kelas 11', 'Matriks', 'Cara menentukan determinan dan invers matriks 2x2');

-- Role read-only: hanya SELECT; kolom password_hash pada akun_siswa DIBLOKIR (column-level grant)
CREATE ROLE mathai_readonly WITH LOGIN PASSWORD 'readonly_dev_only';
GRANT CONNECT ON DATABASE mathai_operasional TO mathai_readonly;
GRANT USAGE ON SCHEMA public TO mathai_readonly;
GRANT SELECT (id, siswa_id, username, kelas, email) ON akun_siswa TO mathai_readonly;
GRANT SELECT ON riwayat_chat_siswa TO mathai_readonly;

-- Role write-only: hanya INSERT + izin SEQUENCE untuk kolom SERIAL (dipakai form /data-operasional)
CREATE ROLE mathai_writer WITH LOGIN PASSWORD 'writer_dev_only';
GRANT CONNECT ON DATABASE mathai_operasional TO mathai_writer;
GRANT USAGE ON SCHEMA public TO mathai_writer;
GRANT INSERT ON akun_siswa, riwayat_chat_siswa TO mathai_writer;
GRANT USAGE, SELECT ON SEQUENCE akun_siswa_id_seq, riwayat_chat_siswa_id_seq TO mathai_writer;

-- Module 27: Tabel audit_log bersifat append-only (hanya INSERT & SELECT)
CREATE TABLE audit_log (
    id SERIAL PRIMARY KEY,
    waktu TIMESTAMPTZ NOT NULL DEFAULT now(),
    user_id VARCHAR(50) NOT NULL,
    role VARCHAR(20) NOT NULL,
    pertanyaan TEXT NOT NULL,
    tool_dipanggil VARCHAR(50),
    akses_diizinkan BOOLEAN NOT NULL,
    ringkasan_data_diakses TEXT
);

-- Role khusus audit log: hanya INSERT & SELECT pada audit_log (tanpa UPDATE/DELETE, tanpa akses tabel siswa)
CREATE ROLE mathai_app WITH LOGIN PASSWORD 'app_dev_only';
GRANT CONNECT ON DATABASE mathai_operasional TO mathai_app;
GRANT USAGE ON SCHEMA public TO mathai_app;
GRANT INSERT, SELECT ON audit_log TO mathai_app;
GRANT USAGE, SELECT ON SEQUENCE audit_log_id_seq TO mathai_app;