package vn.r1.bodam;

import android.media.AudioFormat;
import android.media.AudioManager;
import android.media.AudioTrack;

/** Phát PCM16 16 kHz mono nhận từ HA qua kết nối đang mở. Mở/đóng theo phiên mic. */
final class PhatAm {
    static final int TOC_DO = 16000;
    /** Đệm AudioTrack tối thiểu 60 ms (1920 byte). Bản cũ max(minBuf,3200)*2 ≥ 200 ms — một phần của trễ 1–2 s. */
    static final int DEM_TOI_THIEU = 1920;
    /** Dữ liệu PCM đang chờ trong socket vượt 200 ms thì bỏ khung cũ để trễ không cộng dồn. */
    static final int TON_TOI_DA_BYTE = 6400;
    private AudioTrack track;

    synchronized void mo() {
        if (track != null) return;
        int dem = AudioTrack.getMinBufferSize(TOC_DO, AudioFormat.CHANNEL_OUT_MONO,
                AudioFormat.ENCODING_PCM_16BIT);
        track = new AudioTrack(AudioManager.STREAM_MUSIC, TOC_DO, AudioFormat.CHANNEL_OUT_MONO,
                AudioFormat.ENCODING_PCM_16BIT, Math.max(dem, DEM_TOI_THIEU), AudioTrack.MODE_STREAM);
        track.play();
    }

    synchronized void ghi(byte[] pcm, int len) {
        if (track == null) mo();
        track.write(pcm, 0, len);
    }

    synchronized void dong() {
        if (track == null) return;
        try { track.stop(); } catch (IllegalStateException ignored) { }
        track.release();
        track = null;
    }
}
