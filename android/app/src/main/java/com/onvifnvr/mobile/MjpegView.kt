package com.onvifnvr.mobile

import android.content.Context
import android.graphics.BitmapFactory
import android.widget.ImageView
import java.net.HttpURLConnection
import java.net.URL

class MjpegView(context: Context) : ImageView(context) {
    @Volatile private var running = false
    private var worker: Thread? = null

    fun play(url: String) {
        stop()
        running = true
        worker = Thread {
            try {
                val connection = URL(url).openConnection() as HttpURLConnection
                connection.connectTimeout = 5000
                connection.readTimeout = 15000
                connection.inputStream.use { input ->
                    val buffer = ByteArray(64 * 1024)
                    var collected = ByteArray(0)
                    while (running) {
                        val read = input.read(buffer)
                        if (read <= 0) break
                        collected += buffer.copyOf(read)
                        val start = indexOf(collected, byteArrayOf(0xFF.toByte(), 0xD8.toByte()))
                        val end = if (start >= 0) indexOf(collected, byteArrayOf(0xFF.toByte(), 0xD9.toByte()), start + 2) else -1
                        if (start >= 0 && end > start) {
                            val jpeg = collected.copyOfRange(start, end + 2)
                            collected = collected.copyOfRange(end + 2, collected.size)
                            val bitmap = BitmapFactory.decodeByteArray(jpeg, 0, jpeg.size)
                            if (bitmap != null) post { setImageBitmap(bitmap) }
                        } else if (collected.size > 2_000_000) {
                            collected = ByteArray(0)
                        }
                    }
                }
                connection.disconnect()
            } catch (_: Exception) {
            }
        }
        worker?.start()
    }

    fun stop() {
        running = false
        worker?.interrupt()
        worker = null
    }

    private fun indexOf(data: ByteArray, pattern: ByteArray, from: Int = 0): Int {
        outer@ for (index in from..data.size - pattern.size) {
            for (offset in pattern.indices) {
                if (data[index + offset] != pattern[offset]) continue@outer
            }
            return index
        }
        return -1
    }
}
