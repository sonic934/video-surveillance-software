package com.onvifnvr.mobile

import android.app.NotificationChannel
import android.app.NotificationManager
import android.graphics.BitmapFactory
import android.os.Bundle
import android.os.Handler
import android.os.Looper
import android.widget.Button
import android.widget.EditText
import android.widget.ImageView
import android.widget.LinearLayout
import android.widget.ScrollView
import android.widget.TextView
import androidx.appcompat.app.AppCompatActivity
import android.app.Notification
import org.json.JSONObject
import java.net.HttpURLConnection
import java.net.URL

class MainActivity : AppCompatActivity() {
    private val handler = Handler(Looper.getMainLooper())
    private var base = ""
    private var token = ""
    private var channel = ""
    private var lastEvent = ""
    private lateinit var status: TextView
    private lateinit var preview: ImageView
    private lateinit var events: TextView

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        val root = LinearLayout(this)
        root.orientation = LinearLayout.VERTICAL
        root.setPadding(24, 24, 24, 24)
        val pair = field("Код сопряжения из настроек")
        val user = field("Пользователь")
        val password = field("Пароль")
        password.inputType = android.text.InputType.TYPE_CLASS_TEXT or android.text.InputType.TYPE_TEXT_VARIATION_PASSWORD
        val login = Button(this)
        login.text = "Войти"
        status = TextView(this)
        preview = ImageView(this)
        preview.adjustViewBounds = true
        events = TextView(this)
        val recordOn = Button(this)
        recordOn.text = "Включить запись"
        val recordOff = Button(this)
        recordOff.text = "Остановить запись"
        val left = Button(this)
        left.text = "PTZ влево"
        val stop = Button(this)
        stop.text = "PTZ стоп"
        root.addView(pair)
        root.addView(user)
        root.addView(password)
        root.addView(login)
        root.addView(status)
        root.addView(preview)
        root.addView(recordOn)
        root.addView(recordOff)
        root.addView(left)
        root.addView(stop)
        root.addView(events)
        val scroll = ScrollView(this)
        scroll.addView(root)
        setContentView(scroll)
        ensureChannel()
        login.setOnClickListener {
            Thread {
                try {
                    connect(pair.text.toString().trim(), user.text.toString().trim(), password.text.toString())
                } catch (exc: Exception) {
                    handler.post { status.text = exc.message }
                }
            }.start()
        }
        recordOn.setOnClickListener { postRecord(true) }
        recordOff.setOnClickListener { postRecord(false) }
        left.setOnClickListener { postPtz("move", -0.4f) }
        stop.setOnClickListener { postPtz("stop", 0f) }
        handler.post(tick)
    }

    private val tick = object : Runnable {
        override fun run() {
            if (token.isNotEmpty() && channel.isNotEmpty()) {
                Thread { refresh() }.start()
            }
            handler.postDelayed(this, 1500)
        }
    }

    private fun field(hint: String): EditText {
        val edit = EditText(this)
        edit.hint = hint
        return edit
    }

    private fun connect(payload: String, username: String, password: String) {
        val parsed = parsePair(payload)
        base = parsed.first
        val body = JSONObject()
            .put("pair_token", parsed.second)
            .put("username", username)
            .put("password", password)
        val reply = JSONObject(request("POST", "/api/login", body.toString(), false))
        token = reply.getString("token")
        val channels = JSONObject(request("GET", "/api/channels", null, true)).getJSONArray("channels")
        if (channels.length() > 0) {
            channel = channels.getJSONObject(0).getString("key")
        }
        handler.post { status.text = "Подключено: ${reply.getString("username")}" }
    }

    private fun refresh() {
        try {
            val bytes = requestBytes("GET", "/api/live/$channel.jpg")
            val bitmap = BitmapFactory.decodeByteArray(bytes, 0, bytes.size)
            val eventJson = JSONObject(request("GET", "/api/events", null, true)).getJSONArray("events")
            val lines = StringBuilder()
            var newest = lastEvent
            for (index in eventJson.length() - 1 downTo 0) {
                val item = eventJson.getJSONObject(index)
                val id = item.optString("id")
                lines.append(item.optString("at")).append("  ")
                    .append(item.optString("channel_name")).append(": ")
                    .append(item.optString("kind")).append('\n')
                if (newest.isEmpty()) newest = id
                if (id.isNotEmpty() && lastEvent.isNotEmpty() && id != lastEvent && index == eventJson.length() - 1) {
                    notifyAlarm(item.optString("channel_name"), item.optString("kind"))
                }
            }
            if (eventJson.length() > 0) {
                lastEvent = eventJson.getJSONObject(eventJson.length() - 1).optString("id")
            }
            handler.post {
                if (bitmap != null) preview.setImageBitmap(bitmap)
                events.text = lines.toString()
            }
        } catch (exc: Exception) {
            handler.post { status.text = exc.message }
        }
    }

    private fun postRecord(enabled: Boolean) {
        Thread {
            try {
                request("POST", "/api/record", JSONObject().put("enabled", enabled).toString(), true)
            } catch (exc: Exception) {
                handler.post { status.text = exc.message }
            }
        }.start()
    }

    private fun postPtz(action: String, pan: Float) {
        Thread {
            try {
                val camera = channel.substringBefore(":")
                val body = JSONObject().put("camera_id", camera).put("action", action).put("pan", pan)
                request("POST", "/api/ptz", body.toString(), true)
            } catch (exc: Exception) {
                handler.post { status.text = exc.message }
            }
        }.start()
    }

    private fun parsePair(payload: String): Pair<String, String> {
        val trimmed = payload.trim()
        val without = trimmed.removePrefix("onvifnvr://")
        val hostPort = without.substringBefore("?")
        val token = without.substringAfter("token=", "")
        return "http://$hostPort" to token
    }

    private fun request(method: String, path: String, body: String?, auth: Boolean): String {
        return String(requestBytes(method, path, body, auth), Charsets.UTF_8)
    }

    private fun requestBytes(method: String, path: String, body: String? = null, auth: Boolean = true): ByteArray {
        val connection = URL(base + path).openConnection() as HttpURLConnection
        connection.requestMethod = method
        connection.connectTimeout = 5000
        connection.readTimeout = 8000
        if (auth) connection.setRequestProperty("Authorization", "Bearer $token")
        if (body != null) {
            connection.doOutput = true
            connection.setRequestProperty("Content-Type", "application/json")
            connection.outputStream.use { it.write(body.toByteArray()) }
        }
        val stream = if (connection.responseCode >= 400) connection.errorStream else connection.inputStream
        val data = stream.readBytes()
        if (connection.responseCode >= 400) {
            throw IllegalStateException(String(data, Charsets.UTF_8))
        }
        return data
    }

    private fun ensureChannel() {
        val manager = getSystemService(NotificationManager::class.java)
        manager.createNotificationChannel(NotificationChannel("alarms", "Тревоги", NotificationManager.IMPORTANCE_HIGH))
    }

    private fun notifyAlarm(channelName: String, kind: String) {
        val manager = getSystemService(NotificationManager::class.java)
        val notification = Notification.Builder(this, "alarms")
            .setSmallIcon(android.R.drawable.ic_dialog_alert)
            .setContentTitle("Тревога")
            .setContentText("$channelName: $kind")
            .build()
        manager.notify(kind.hashCode(), notification)
    }
}
