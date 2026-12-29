package com.onvifnvr.mobile

import android.content.Intent
import android.net.Uri
import android.os.Bundle
import android.os.Handler
import android.os.Looper
import android.widget.ArrayAdapter
import android.widget.Button
import android.widget.EditText
import android.widget.LinearLayout
import android.widget.ScrollView
import android.widget.Spinner
import android.widget.TextView
import android.widget.VideoView
import androidx.appcompat.app.AppCompatActivity
import org.json.JSONArray
import org.json.JSONObject
import java.io.File
import java.net.HttpURLConnection
import java.net.URL
import java.net.URLEncoder
import java.text.SimpleDateFormat
import java.util.Date
import java.util.Locale

class MainActivity : AppCompatActivity() {
    private val handler = Handler(Looper.getMainLooper())
    private var base = ""
    private var token = ""
    private var channels = JSONArray()
    private lateinit var status: TextView
    private lateinit var live: MjpegView
    private lateinit var channelBox: Spinner
    private lateinit var archiveList: LinearLayout
    private lateinit var eventList: LinearLayout
    private lateinit var player: VideoView
    private lateinit var dateField: EditText

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        val root = LinearLayout(this)
        root.orientation = LinearLayout.VERTICAL
        root.setPadding(24, 24, 24, 24)
        val pair = field("Строка сопряжения из QR")
        val user = field("Пользователь")
        val password = field("Пароль")
        password.inputType = android.text.InputType.TYPE_CLASS_TEXT or android.text.InputType.TYPE_TEXT_VARIATION_PASSWORD
        val login = button("Войти")
        status = TextView(this)
        channelBox = Spinner(this)
        live = MjpegView(this)
        live.adjustViewBounds = true
        live.minimumHeight = 360
        val recordOn = button("Включить запись")
        val recordOff = button("Остановить запись")
        dateField = field("Дата архива ГГГГ-ММ-ДД")
        dateField.setText(SimpleDateFormat("yyyy-MM-dd", Locale.US).format(Date()))
        val loadArchive = button("Показать архив")
        archiveList = LinearLayout(this)
        archiveList.orientation = LinearLayout.VERTICAL
        player = VideoView(this)
        eventList = LinearLayout(this)
        eventList.orientation = LinearLayout.VERTICAL
        val loadEvents = button("Обновить события")
        listOf(pair, user, password, login, status, channelBox, live, recordOn, recordOff, dateField, loadArchive, archiveList, player, loadEvents, eventList)
            .forEach { root.addView(it) }
        val scroll = ScrollView(this)
        scroll.addView(root)
        setContentView(scroll)
        if (android.os.Build.VERSION.SDK_INT >= 33) {
            requestPermissions(arrayOf(android.Manifest.permission.POST_NOTIFICATIONS), 1)
        }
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
        loadArchive.setOnClickListener { Thread { loadArchive() }.start() }
        loadEvents.setOnClickListener { Thread { loadEvents() }.start() }
        channelBox.setOnItemSelectedListener(object : android.widget.AdapterView.OnItemSelectedListener {
            override fun onItemSelected(parent: android.widget.AdapterView<*>?, view: android.view.View?, position: Int, id: Long) {
                if (token.isNotEmpty()) startLive()
            }
            override fun onNothingSelected(parent: android.widget.AdapterView<*>?) {}
        })
    }

    override fun onDestroy() {
        live.stop()
        super.onDestroy()
    }

    private fun field(hint: String): EditText {
        val edit = EditText(this)
        edit.hint = hint
        return edit
    }

    private fun button(text: String): Button {
        val button = Button(this)
        button.text = text
        return button
    }

    private fun connect(payload: String, username: String, password: String) {
        val parsed = parsePair(payload)
        base = parsed.first
        val body = JSONObject().put("pair_token", parsed.second).put("username", username).put("password", password)
        val reply = JSONObject(request("POST", "/api/login", body.toString(), false))
        token = reply.getString("token")
        channels = JSONObject(request("GET", "/api/channels", null, true)).getJSONArray("channels")
        val labels = ArrayList<String>()
        for (index in 0 until channels.length()) {
            val item = channels.getJSONObject(index)
            labels.add(item.optString("camera") + " / " + item.optString("name"))
        }
        handler.post {
            channelBox.adapter = ArrayAdapter(this, android.R.layout.simple_spinner_dropdown_item, labels)
            status.text = "Подключено: ${reply.getString("username")}"
            startLive()
        }
        val service = Intent(this, AlarmService::class.java).putExtra("base", base).putExtra("token", token)
        startForegroundService(service)
        loadEvents()
    }

    private fun selectedChannel(): JSONObject? {
        val index = channelBox.selectedItemPosition
        if (index < 0 || index >= channels.length()) return null
        return channels.getJSONObject(index)
    }

    private fun startLive() {
        val channel = selectedChannel() ?: return
        val key = channel.getString("key")
        live.play("$base/api/live/$key.mjpg?token=${URLEncoder.encode(token, "UTF-8")}")
    }

    private fun loadArchive() {
        try {
            val channel = selectedChannel() ?: return
            val date = dateField.text.toString().trim()
            val items = JSONObject(request("GET", "/api/archive?channel=${channel.getString("key")}&date=$date", null, true)).getJSONArray("items")
            handler.post {
                archiveList.removeAllViews()
                for (index in 0 until items.length()) {
                    val item = items.getJSONObject(index)
                    val row = button(item.optString("started_at") + "  " + item.optString("kind"))
                    row.setOnClickListener { playRange(item.optString("started_at"), item.optString("ended_at"), false) }
                    val download = button("Скачать клип")
                    download.setOnClickListener { playRange(item.optString("started_at"), item.optString("ended_at"), true) }
                    archiveList.addView(row)
                    archiveList.addView(download)
                }
            }
        } catch (exc: Exception) {
            handler.post { status.text = exc.message }
        }
    }

    private fun loadEvents() {
        try {
            val events = JSONObject(request("GET", "/api/events", null, true)).getJSONArray("events")
            handler.post {
                eventList.removeAllViews()
                for (index in events.length() - 1 downTo 0) {
                    val item = events.getJSONObject(index)
                    val row = button(item.optString("at") + "  " + item.optString("channel_name") + ": " + item.optString("kind"))
                    row.setOnClickListener {
                        selectChannel(item.optString("channel_key"))
                        val start = item.optString("at")
                        playRange(start, plusSeconds(start, 30), false)
                    }
                    eventList.addView(row)
                    val snap = android.widget.ImageView(this)
                    eventList.addView(snap)
                    Thread {
                        try {
                            val bytes = requestBytes("GET", "/api/events/${item.optString("id")}.jpg")
                            val bitmap = android.graphics.BitmapFactory.decodeByteArray(bytes, 0, bytes.size)
                            handler.post { if (bitmap != null) snap.setImageBitmap(bitmap) }
                        } catch (_: Exception) {
                        }
                    }.start()
                }
            }
        } catch (exc: Exception) {
            handler.post { status.text = exc.message }
        }
    }

    private fun selectChannel(key: String) {
        for (index in 0 until channels.length()) {
            if (channels.getJSONObject(index).optString("key") == key) {
                handler.post { channelBox.setSelection(index) }
                return
            }
        }
    }

    private fun playRange(start: String, end: String, download: Boolean) {
        Thread {
            try {
                val channel = selectedChannel() ?: return@Thread
                val path = if (download) "/api/clip" else "/api/archive/play"
                val query = "$path?channel=${channel.getString("key")}&start=${URLEncoder.encode(start, "UTF-8")}&end=${URLEncoder.encode(end, "UTF-8")}"
                val bytes = requestBytes("GET", query)
                val folder = if (download) (getExternalFilesDir(null) ?: cacheDir) else cacheDir
                val file = File(folder, if (download) "clip.mp4" else "play.mp4")
                file.writeBytes(bytes)
                handler.post {
                    if (download) {
                        status.text = "Клип сохранён: ${file.absolutePath}"
                    } else {
                        player.setVideoURI(Uri.fromFile(file))
                        player.start()
                    }
                }
            } catch (exc: Exception) {
                handler.post { status.text = exc.message }
            }
        }.start()
    }

    private fun plusSeconds(start: String, seconds: Int): String {
        val format = SimpleDateFormat("yyyy-MM-dd'T'HH:mm:ss", Locale.US)
        val moment = format.parse(start) ?: return start
        return format.format(Date(moment.time + seconds * 1000L))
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

    private fun parsePair(payload: String): Pair<String, String> {
        val without = payload.trim().removePrefix("onvifnvr://")
        return "http://${without.substringBefore("?")}" to without.substringAfter("token=", "")
    }

    private fun request(method: String, path: String, body: String?, auth: Boolean): String {
        return String(requestBytes(method, path, body, auth), Charsets.UTF_8)
    }

    private fun requestBytes(method: String, path: String, body: String? = null, auth: Boolean = true): ByteArray {
        val connection = URL(base + path).openConnection() as HttpURLConnection
        connection.requestMethod = method
        connection.connectTimeout = 8000
        connection.readTimeout = 60000
        if (auth) connection.setRequestProperty("Authorization", "Bearer $token")
        if (body != null) {
            connection.doOutput = true
            connection.setRequestProperty("Content-Type", "application/json")
            connection.outputStream.use { it.write(body.toByteArray()) }
        }
        val stream = if (connection.responseCode >= 400) connection.errorStream else connection.inputStream
        val data = stream.readBytes()
        if (connection.responseCode >= 400) throw IllegalStateException(String(data, Charsets.UTF_8))
        return data
    }
}
