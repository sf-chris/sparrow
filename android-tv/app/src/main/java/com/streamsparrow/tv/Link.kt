package com.streamsparrow.tv

import android.content.Context
import android.content.Intent
import android.content.SharedPreferences
import android.os.Handler
import android.os.Looper
import java.io.IOException
import java.net.URL
import java.util.concurrent.Executors
import org.json.JSONException
import org.json.JSONObject

/**
 * The TV's line to Sparrow, one per process: the server address and this TV's
 * key, the long poll that brings commands from a phone, and the latest welcome
 * (the code to connect with, who is connected). The activity listens while it
 * is open; otherwise a play brings it to the front.
 */
object Link {
    interface Listener {
        fun onCommand(command: JSONObject)
        fun onChanged()
    }

    private const val PENDING_MS = 15 * 60 * 1000L
    private val BACKOFF = longArrayOf(2_000, 5_000, 10_000, 20_000, 30_000)

    val main = Handler(Looper.getMainLooper())
    private lateinit var context: Context
    private lateinit var prefs: SharedPreferences
    private val reports = Executors.newSingleThreadExecutor()

    @Volatile var server: String? = null
        private set
    @Volatile private var token: String? = null
    @Volatile private var after = 0L
    @Volatile var code = ""
        private set
    @Volatile var people: List<String> = emptyList()
        private set
    /** Heard from the server since the address was set. */
    @Volatile var welcomed = false
        private set
    /** The last call failed for want of the server (not a refusal). */
    @Volatile var offline = false
        private set

    /** Main thread only. */
    var listener: Listener? = null
    private var pending: JSONObject? = null
    private var pendingAt = 0L

    private var generation = 0
    private var loop: Thread? = null

    fun init(app: Context) {
        if (::context.isInitialized) return
        context = app.applicationContext
        prefs = context.getSharedPreferences("link", Context.MODE_PRIVATE)
        server = prefs.getString("server", null)
        token = prefs.getString("token", null)
        after = prefs.getLong("after", 0)
    }

    /** A new address forgets the old TV key. False when it can't be an address. */
    fun setServer(raw: String): Boolean {
        val address = normalize(raw) ?: return false
        if (address == server) return true
        synchronized(this) {
            server = address
            token = null
            after = 0
            code = ""
            people = emptyList()
            welcomed = false
            offline = false
            prefs.edit().putString("server", address).remove("token").putLong("after", 0).apply()
            generation++
            loop?.interrupt()
            loop = null
        }
        changed()
        ensure()
        return true
    }

    /** Keep the line open (from the activity and the listening service). */
    @Synchronized
    fun ensure() {
        if (server == null || loop?.isAlive == true) return
        val mine = ++generation
        loop = Thread({ run(mine) }, "sparrow-link").apply {
            isDaemon = true
            start()
        }
    }

    private fun run(mine: Int) {
        var failures = 0
        var started = false
        while (mine == generation) {
            val base = server ?: return
            try {
                if (!started) {
                    start(base)
                    started = true
                }
                val reply = Api.call(base, "GET", "/api/v1/screen/wait?after=$after", token = token, readTimeoutMs = 45_000)
                if (mine != generation) return
                val seq = reply.optLong("seq", 0)
                if (seq < after) {
                    // The server started again and counts from nothing.
                    setAfter(0)
                    continue
                }
                welcome(reply)
                val commands = reply.optJSONArray("commands")
                val list = (0 until (commands?.length() ?: 0)).mapNotNull { commands?.optJSONObject(it) }
                for (command in list.sortedBy { it.optLong("seq") }) {
                    if (command.optLong("seq") > after) {
                        setAfter(command.optLong("seq"))
                        dispatch(command)
                    }
                }
                if (seq > after) setAfter(seq)
                failures = 0
                online(true)
            } catch (e: ApiError) {
                if (e.status == 401) {
                    // This TV was forgotten: become a new one with a new code.
                    synchronized(this) {
                        token = null
                        prefs.edit().remove("token").putLong("after", 0).apply()
                        after = 0
                    }
                    started = false
                    continue
                }
                online(e.status in 200..499)
                if (!pause(failures++)) return
            } catch (e: IOException) {
                online(false)
                if (!pause(failures++)) return
            } catch (e: JSONException) {
                online(false)
                if (!pause(failures++)) return
            }
        }
    }

    private fun pause(failures: Int): Boolean = try {
        Thread.sleep(BACKOFF[minOf(failures, BACKOFF.size - 1)])
        true
    } catch (e: InterruptedException) {
        false
    }

    private fun start(base: String) {
        val body = JSONObject().put("token", token ?: "").put("abilities", Codecs.abilities())
        val reply = Api.call(base, "POST", "/api/v1/screen/start", body)
        val fresh = reply.optString("token")
        if (fresh.isNotEmpty()) {
            synchronized(this) {
                token = fresh
                after = 0
                prefs.edit().putString("token", fresh).putLong("after", 0).apply()
            }
        }
        welcome(reply)
    }

    /** Written before the command runs, and to disk at once: a play the TV already
     *  took must not start again after a power cut (the server keeps it 15 minutes). */
    private fun setAfter(value: Long) {
        after = value
        prefs.edit().putLong("after", value).commit()
    }

    private fun welcome(reply: JSONObject) {
        val names = reply.optJSONArray("people")
        val list = (0 until (names?.length() ?: 0)).map { names!!.optString(it) }.filter { it.isNotBlank() }
        val newCode = reply.optString("code", code)
        val changed = !welcomed || newCode != code || list != people || offline
        code = newCode
        people = list
        welcomed = true
        offline = false
        if (changed) changed()
    }

    private fun online(reached: Boolean) {
        if (offline == !reached) return
        offline = !reached
        changed()
    }

    private fun changed() = main.post { listener?.onChanged() }

    private fun dispatch(command: JSONObject) = main.post {
        val open = listener
        when {
            open != null -> open.onCommand(command)
            command.optString("type") == "play" -> {
                pending = command
                pendingAt = System.currentTimeMillis()
                bringToFront()
            }
            command.optString("type") == "stop" -> pending = null
        }
    }

    /** Main thread: a play that came while the app was closed, if still fresh. */
    fun takePending(): JSONObject? {
        val command = pending
        pending = null
        return command?.takeIf { System.currentTimeMillis() - pendingAt < PENDING_MS }
    }

    private fun bringToFront() {
        // Works once the install script has let the app draw over others;
        // otherwise Android ignores it and the play waits for the app to open.
        runCatching {
            context.startActivity(
                Intent(context, MainActivity::class.java).addFlags(
                    Intent.FLAG_ACTIVITY_NEW_TASK or Intent.FLAG_ACTIVITY_REORDER_TO_FRONT,
                ),
            )
        }
    }

    /** Where the TV is and what it plays; sent in order, failures dropped. */
    fun report(state: JSONObject) {
        val base = server ?: return
        val key = token ?: return
        reports.execute {
            runCatching { Api.call(base, "POST", "/api/v1/screen/state", state, token = key) }
        }
    }

    /** A path from the server, made whole. */
    fun resolve(path: String): String {
        if (path.startsWith("http://") || path.startsWith("https://")) return path
        return (server ?: "") + (if (path.startsWith("/")) path else "/$path")
    }

    /** "abc.h.streamsparrow.com:8382" → "https://abc.h.streamsparrow.com:8382"; paths dropped. */
    fun normalize(raw: String): String? {
        var text = raw.trim().trimEnd('/')
        if (text.isEmpty()) return null
        if (!text.startsWith("http://") && !text.startsWith("https://")) {
            text = (if (text.contains("streamsparrow.com")) "https://" else "http://") + text
        }
        return try {
            val url = URL(text)
            if (url.host.isNullOrBlank() || !url.host.contains('.') && url.host != "localhost") return null
            url.protocol + "://" + url.host + (if (url.port != -1) ":${url.port}" else "")
        } catch (e: Exception) {
            null
        }
    }
}
