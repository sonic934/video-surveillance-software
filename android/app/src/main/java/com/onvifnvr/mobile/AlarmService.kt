package com.onvifnvr.mobile

import android.app.Notification
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.Service
import android.content.Intent
import android.os.IBinder
import org.json.JSONObject
import java.net.HttpURLConnection
import java.net.URL

class AlarmService : Service() {
    @Volatile private var running = false
    private var worker: Thread? = null

    override fun onBind(intent: Intent?): IBinder? = null

    override fun onStartCommand(intent: Intent?, flags: Int, startId: Int): Int {
        val base = intent?.getStringExtra("base").orEmpty()
        val token = intent?.getStringExtra("token").orEmpty()
        ensureChannels()
        startForeground(1, statusNotification("Ожидание тревог"))
        if (worker == null) {
            running = true
            worker = Thread { poll(base, token) }
            worker?.start()
        }
        return START_STICKY
    }

    override fun onDestroy() {
        running = false
        worker?.interrupt()
        super.onDestroy()
    }

    private fun poll(base: String, token: String) {
        var lastId = ""
        while (running) {
            try {
                val events = JSONObject(get(base, token, "/api/events")).getJSONArray("events")
                if (events.length() > 0) {
                    val newest = events.getJSONObject(events.length() - 1)
                    val id = newest.optString("id")
                    if (lastId.isNotEmpty() && id.isNotEmpty() && id != lastId) {
                        val text = newest.optString("channel_name") + ": " + newest.optString("kind")
                        val manager = getSystemService(NotificationManager::class.java)
                        manager.notify(
                            id.hashCode(),
                            Notification.Builder(this, "alarms")
                                .setSmallIcon(android.R.drawable.ic_dialog_alert)
                                .setContentTitle("Тревога")
                                .setContentText(text)
                                .build(),
                        )
                    }
                    if (id.isNotEmpty()) lastId = id
                }
            } catch (_: Exception) {
            }
            try {
                Thread.sleep(3000)
            } catch (_: InterruptedException) {
                return
            }
        }
    }

    private fun get(base: String, token: String, path: String): String {
        val connection = URL(base + path).openConnection() as HttpURLConnection
        connection.setRequestProperty("Authorization", "Bearer $token")
        connection.connectTimeout = 5000
        connection.readTimeout = 8000
        return connection.inputStream.bufferedReader().readText()
    }

    private fun ensureChannels() {
        val manager = getSystemService(NotificationManager::class.java)
        manager.createNotificationChannel(NotificationChannel("status", "Сервер", NotificationManager.IMPORTANCE_LOW))
        manager.createNotificationChannel(NotificationChannel("alarms", "Тревоги", NotificationManager.IMPORTANCE_HIGH))
    }

    private fun statusNotification(text: String): Notification {
        return Notification.Builder(this, "status")
            .setSmallIcon(android.R.drawable.ic_menu_view)
            .setContentTitle("Видеонаблюдение")
            .setContentText(text)
            .build()
    }
}
