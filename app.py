from flask import Flask, render_template, request, jsonify
import requests
import datetime
import time

app = Flask(__name__)
# ==========================================================
# VARIABEL GLOBAL (Di bagian atas file)
# ==========================================================
last_health_alert = 0 
streak_abnormal_bpm = 0
streak_abnormal_suhu = 0
# Tambahkan variabel global ini di paling atas file (di bawah last_health_alert)
last_saved_minute = ""

# KITA NAIKKAN BATASNYA (Misal ESP ngirim per 1 detik, ini berarti butuh 15 detik konstan)
BATAS_STREAK = 15 

# Memori untuk mengecek loncatan
last_valid_bpm = 80 
last_valid_suhu = 36.5
# ==========================================================
# 1. KONFIGURASI FIREBASE & FONNTE (WAJIB DIISI)
# ==========================================================
FIREBASE_URL = "https://smartmedicinebox-pa-default-rtdb.asia-southeast1.firebasedatabase.app"

# Masukkan nomor WA tujuan (Contoh: 08123456789 atau 628123456789)
WA_PHONE = "085815664516" 
# Masukkan Token Fonnte Anda (Dapat dari menu Device di web Fonnte)
FONNTE_TOKEN = "DDhnmyxDXCbkwSAt9x2Y"

rtc_command = ""
last_health_alert = 0 # Mencegah spam WA beruntun

@app.route('/')
def home():
    return render_template('index.html')

# ==========================================================
# 2. FUNGSI KIRIM WHATSAPP (FONNTE API)
# ==========================================================
def kirim_wa(pesan):
    url = "https://api.fonnte.com/send"
    headers = {
        'Authorization': FONNTE_TOKEN
    }
    data = {
        'target': WA_PHONE,
        'message': pesan,
        'countryCode': '62' # Pastikan menggunakan kode negara Indonesia
    }
    
    try:
        response = requests.post(url, headers=headers, data=data)
        if response.status_code == 200:
            print("=> Notif WA (Fonnte) Berhasil Terkirim!")
        else:
            print(f"=> Gagal Kirim WA. Detail: {response.text}")
    except Exception as e:
        print(f"=> Error Fonnte: {e}")

# ==========================================================
# 3. RUTE SENSOR KESEHATAN & REKAM JEJAK GRAFIK (LOGGING)
# ==========================================================
@app.route('/api/sensor', methods=['POST'])
def receive_sensor():
    global last_health_alert, last_saved_minute
    data = request.json
    if data:
        bpm = data.get("HR", 0)
        suhu = data.get("T", 0.0)
        
        # 1. Update Real-time (Untuk Kartu Angka)
        try:
            requests.patch(f"{FIREBASE_URL}/kesehatan.json", json={"bpm": bpm, "suhu": suhu})
        except:
            pass

        # 2. Rekam Jejak per Menit (Untuk Grafik 1 Jam / 24 Jam)
        # Ambil jam & menit saat ini (contoh: "14:30")
        waktu_sekarang = datetime.datetime.now()
        menit_sekarang = waktu_sekarang.strftime("%H:%M")
        hari_ini = waktu_sekarang.strftime("%Y-%m-%d")

        # Jika menitnya berganti, simpan 1 titik data ke Firebase Riwayat!
        if menit_sekarang != last_saved_minute:
            try:
                # Simpan ke riwayat_grafik/tanggal/jam_menit
                requests.patch(f"{FIREBASE_URL}/riwayat_grafik/{hari_ini}/{menit_sekarang}.json", json={"bpm": bpm, "suhu": suhu})
                last_saved_minute = menit_sekarang
            except:
                pass

        # 1. FILTER ALAT TIDAK DIPAKAI / BARU NYALA
        if bpm < 30 and suhu < 30:
            streak_abnormal_bpm = 0
            streak_abnormal_suhu = 0
            return jsonify({"status": "ignored_sensor_off"}), 200

        # 2. FILTER LONCATAN TIDAK MASUK AKAL (DELTA CHECK)
        # Jika BPM loncat lebih dari 40 angka dalam sedetik, abaikan!
        if abs(bpm - last_valid_bpm) > 40:
            return jsonify({"status": "ignored_noise_spike"}), 200
            
        # Jika Suhu loncat lebih dari 3 derajat dalam sedetik, abaikan!
        if abs(suhu - last_valid_suhu) > 3.0:
            return jsonify({"status": "ignored_temp_spike"}), 200

        # Jika data lolos dari filter noise, simpan sebagai data valid terakhir
        last_valid_bpm = bpm
        last_valid_suhu = suhu

        # 3. CEK ABNORMALITAS BPM
        is_bpm_bahaya = False
        if (30 <= bpm < 60) or (bpm > 100): 
            is_bpm_bahaya = True

        if is_bpm_bahaya:
            streak_abnormal_bpm += 1
        else:
            streak_abnormal_bpm = 0

        # 4. CEK ABNORMALITAS SUHU
        is_suhu_bahaya = False
        if (30 <= suhu < 36.0) or (suhu > 37.5):
            is_suhu_bahaya = True

        if is_suhu_bahaya:
            streak_abnormal_suhu += 1
        else:
            streak_abnormal_suhu = 0

        # 5. KIRIM WA JIKA STREAK TERPENUHI
        waktu_sekarang = time.time()
        if (waktu_sekarang - last_health_alert) > 300: 
            pesan_bahaya = ""

            if streak_abnormal_bpm >= BATAS_STREAK:
                if bpm < 60:
                    pesan_bahaya += f"- BPM: {bpm} (Detak Jantung Lemah)\n"
                else:
                    pesan_bahaya += f"- BPM: {bpm} (Detak Jantung Cepat)\n"

            if streak_abnormal_suhu >= BATAS_STREAK:
                if suhu < 36.0:
                    pesan_bahaya += f"- Suhu: {suhu}°C (Hipotermia/Rendah)\n"
                else:
                    pesan_bahaya += f"- Suhu: {suhu}°C (Demam/Tinggi)\n"

            if pesan_bahaya != "":
                pesan_wa = f"⚠️ *[DARURAT MEDIS]*\nTerdeteksi anomali kesehatan pada lansia saat ini:\n\n{pesan_bahaya}\nSegera lakukan pengecekan fisik!"
                kirim_wa(pesan_wa)
                last_health_alert = waktu_sekarang

        return jsonify({"status": "success"}), 200
    return jsonify({"status": "error"}), 400

# ==========================================================
# 4. RUTE STATUS OBAT (Dari ESP32) -> Firebase & WA
# ==========================================================
@app.route('/api/status_obat', methods=['POST'])
def status_obat():
    data = request.json
    if data:
        kotak = data.get('kotak')
        status = data.get('status') # "dering", "diminum", atau "terlewat"
        
        hari_ini = datetime.datetime.now().strftime("%Y-%m-%d")
        waktu_sekarang = datetime.datetime.now().strftime("%H:%M:%S")

        # Kirim Pesan WA
        if status == "dering":
            kirim_wa(f"🔔 *[PENGINGAT OBAT]*\nAlarm Kotak {kotak} sedang berbunyi pada jam {waktu_sekarang}. Mohon pastikan lansia mengambil obatnya.")
        
        elif status == "terlewat":
            kirim_wa(f"🚨 *[PERINGATAN KELALAIAN]*\nObat dari Kotak {kotak} *BELUM DIAMBIL* setelah 1 menit berlalu. Mohon hubungi lansia sekarang juga!")
            log_data = {"waktu": waktu_sekarang, "kotak": kotak, "status": "Terlewat"}
            requests.post(f"{FIREBASE_URL}/riwayat_obat/{hari_ini}.json", json=log_data)
            
        elif status == "diminum":
            kirim_wa(f"✅ *[INFO OBAT]*\nObat dari Kotak {kotak} telah berhasil diminum. Terima kasih.")
            log_data = {"waktu": waktu_sekarang, "kotak": kotak, "status": "Diminum"}
            requests.post(f"{FIREBASE_URL}/riwayat_obat/{hari_ini}.json", json=log_data)

        return jsonify({"status": "ok"}), 200
    return jsonify({"status": "error"}), 400

# ==========================================================
# 5. RUTE JADWAL & RTC
# ==========================================================
@app.route('/api/jadwal_esp', methods=['GET'])
def jadwal_esp():
    url = f"{FIREBASE_URL}/jadwal.json"
    try:
        data = requests.get(url).json()
        if not data: data = {}
        def get_times(kotak):
            if not kotak: return ""
            times = []
            for _, val in kotak.items():
                if 'waktu' in val:
                    times.extend([t.strip() for t in val['waktu'].split(',')])
            return ",".join(times)
            
        return f"{get_times(data.get('kotak_1'))}|{get_times(data.get('kotak_2'))}|{get_times(data.get('kotak_3'))}", 200
    except:
        return "||", 200

@app.route('/api/set_rtc', methods=['POST'])
def set_rtc():
    global rtc_command
    if request.json and 'rtc_time' in request.json:
        rtc_command = request.json['rtc_time']
    return jsonify({"status": "ok"}), 200

@app.route('/api/get_rtc_command', methods=['GET'])
def get_rtc_command():
    global rtc_command
    cmd = rtc_command
    rtc_command = ""
    return cmd, 200

if __name__ == '__main__':
    app.run(host='0.0.0.0', port=5000, debug=True)