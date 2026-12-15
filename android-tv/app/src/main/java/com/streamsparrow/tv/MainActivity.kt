package com.streamsparrow.tv

import android.app.Activity
import android.content.Intent
import android.graphics.BitmapFactory
import android.net.Uri
import android.os.Bundle
import android.util.TypedValue
import android.view.KeyEvent
import android.view.View
import android.view.inputmethod.EditorInfo
import android.view.inputmethod.InputMethodManager
import android.widget.Button
import android.widget.EditText
import android.widget.ImageView
import android.widget.ProgressBar
import android.widget.TextView
import androidx.annotation.OptIn
import androidx.media3.common.C
import androidx.media3.common.MediaItem
import androidx.media3.common.MimeTypes
import androidx.media3.common.PlaybackException
import androidx.media3.common.Player
import androidx.media3.common.TrackSelectionOverride
import androidx.media3.common.Tracks
import androidx.media3.common.util.UnstableApi
import androidx.media3.datasource.DefaultDataSource
import androidx.media3.datasource.DefaultHttpDataSource
import androidx.media3.exoplayer.ExoPlayer
import androidx.media3.exoplayer.source.DefaultMediaSourceFactory
import androidx.media3.ui.CaptionStyleCompat
import androidx.media3.ui.PlayerView
import java.net.HttpURLConnection
import java.net.URL
import org.json.JSONObject

/**
 * The TV's one screen: connect by code, wait for a phone, and play what it
 * sends. The phone is the remote; the TV's own remote can pause, skip and stop.
 */
@OptIn(UnstableApi::class)
class MainActivity : Activity(), Link.Listener {
    private enum class Screen { SETUP, STARTING, CONNECT, READY, LOADING, PLAYING, MESSAGE }

    private lateinit var playerView: PlayerView
    private lateinit var brand: View
    private lateinit var connect: View
    private lateinit var ready: View
    private lateinit var loading: View
    private lateinit var message: TextView
    private lateinit var setup: View
    private lateinit var overlay: View
    private lateinit var status: TextView
    private lateinit var codeView: TextView
    private lateinit var qr: ImageView
    private lateinit var peopleView: TextView
    private lateinit var addView: TextView
    private lateinit var poster: ImageView
    private lateinit var loadingTitle: TextView
    private lateinit var loadingEpisode: TextView
    private lateinit var overlayTitle: TextView
    private lateinit var pausedView: TextView
    private lateinit var timeView: TextView
    private lateinit var bar: ProgressBar
    private lateinit var address: EditText

    private var screen: Screen? = null
    private var qrFor = ""
    private var visible = false

    // What plays: the phone's play command, and where it stands.
    private var player: ExoPlayer? = null
    private var playing: JSONObject? = null
    private var sessionId = ""
    private var subtitle = -1
    private var muted = false
    private var shown = false // The first picture is up.
    private var lastReport = ""
    private var messageUntil = 0L

    private val tick = object : Runnable {
        override fun run() {
            report(force = true)
            Link.main.postDelayed(this, 5_000)
        }
    }
    private val hideOverlay = Runnable {
        if (player?.playWhenReady != false) {
            overlay.visibility = View.GONE
            subtitlesAt(SUBTITLES_BOTTOM)
        }
    }
    private val clock = object : Runnable {
        override fun run() {
            drawTime()
            if (overlay.visibility == View.VISIBLE) Link.main.postDelayed(this, 500)
        }
    }
    private val backToReady = Runnable { render() }

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        setContentView(R.layout.activity_main)
        playerView = findViewById(R.id.player)
        brand = findViewById(R.id.brand)
        connect = findViewById(R.id.connect)
        ready = findViewById(R.id.ready)
        loading = findViewById(R.id.loading)
        message = findViewById(R.id.message)
        setup = findViewById(R.id.setup)
        overlay = findViewById(R.id.overlay)
        status = findViewById(R.id.status)
        codeView = findViewById(R.id.code)
        qr = findViewById(R.id.qr)
        peopleView = findViewById(R.id.people)
        addView = findViewById(R.id.add)
        poster = findViewById(R.id.poster)
        loadingTitle = findViewById(R.id.loading_title)
        loadingEpisode = findViewById(R.id.loading_episode)
        overlayTitle = findViewById(R.id.overlay_title)
        pausedView = findViewById(R.id.paused)
        timeView = findViewById(R.id.time)
        bar = findViewById(R.id.bar)
        address = findViewById(R.id.address)
        Fonts.apply(findViewById(R.id.root))

        playerView.subtitleView?.apply {
            setStyle(
                CaptionStyleCompat(
                    0xFFFFFFFF.toInt(), 0, 0, CaptionStyleCompat.EDGE_TYPE_OUTLINE, 0xFF000000.toInt(),
                    Fonts.get(this@MainActivity, "600"),
                ),
            )
            // Fixed, so lifting the cues above the overlay doesn't shrink them.
            setFixedTextSize(TypedValue.COMPLEX_UNIT_DIP, 30f)
        }

        subtitlesAt(SUBTITLES_BOTTOM)
        findViewById<Button>(R.id.go).setOnClickListener { submitAddress() }
        address.setOnEditorActionListener { _, action, _ ->
            if (action == EditorInfo.IME_ACTION_GO || action == EditorInfo.IME_ACTION_DONE) {
                submitAddress()
                true
            } else {
                false
            }
        }

        takeServer(intent)
        ListenService.start(this)
    }

    override fun onNewIntent(intent: Intent) {
        super.onNewIntent(intent)
        setIntent(intent)
        takeServer(intent)
    }

    /** The install script names the server: `am start … --es server <url>`. */
    private fun takeServer(intent: Intent?) {
        intent?.getStringExtra("server")?.let { Link.setServer(it) }
    }

    override fun onStart() {
        super.onStart()
        visible = true
        Link.listener = this
        Link.ensure()
    }

    override fun onResume() {
        super.onResume()
        Link.takePending()?.let { play(it) }
        render()
    }

    override fun onStop() {
        super.onStop()
        visible = false
        Link.listener = null
        // Home or another app: stop, so the phone knows and the place is kept.
        if (player != null) stop(report = true, show = false)
    }

    override fun onDestroy() {
        Link.main.removeCallbacksAndMessages(null)
        player?.release()
        player = null
        super.onDestroy()
    }

    // ── Commands from the phone ─────────────────────────────────────────────

    override fun onCommand(command: JSONObject) {
        val current = player
        when (command.optString("type")) {
            "play" -> play(command)
            "pause" -> current?.pause()
            "resume" -> current?.play()
            "seek" -> current?.seekTo((command.optDouble("position", 0.0) * 1000).toLong().coerceAtLeast(0))
            "stop" -> if (current != null || screen == Screen.LOADING) stop(report = true, show = true)
            "subtitle" -> {
                subtitle = command.optInt("index", -1)
                applySubtitle()
            }
            "mute" -> {
                muted = command.optBoolean("muted", false)
                current?.volume = if (muted) 0f else 1f
            }
            "people" -> render()
        }
        when (command.optString("type")) {
            "seek", "subtitle", "mute" -> report(force = true) // Pause and resume report themselves.
        }
        if (command.optString("type") in setOf("pause", "resume", "seek")) showOverlay(stay = current?.playWhenReady == false)
    }

    override fun onChanged() {
        if (screen != Screen.PLAYING && screen != Screen.LOADING) render()
        else status.visibility = View.GONE
    }

    // ── Playing ──────────────────────────────────────────────────────────────

    private fun play(command: JSONObject) {
        release()
        Link.main.removeCallbacks(backToReady)
        messageUntil = 0
        playing = command
        sessionId = command.optString("session_id")
        subtitle = command.optInt("subtitle", -1)
        shown = false
        lastReport = ""

        val title = command.optString("title")
        val episode = command.optString("episode")
        loadingTitle.text = title
        loadingEpisode.text = episode
        loadingEpisode.visibility = if (episode.isBlank()) View.GONE else View.VISIBLE
        overlayTitle.text = if (episode.isBlank()) title else "$title · $episode"
        loadPoster(command.optString("poster").takeIf { it.isNotBlank() && it != "null" })
        show(Screen.LOADING)

        val url = Link.resolve(command.optString("url"))
        val type = command.optString("content_type")
        val mime = when {
            type.contains("mpegurl", ignoreCase = true) || url.contains(".m3u8") -> MimeTypes.APPLICATION_M3U8
            type == "video/webm" -> MimeTypes.VIDEO_WEBM
            else -> MimeTypes.VIDEO_MP4
        }
        val subtitles = command.optJSONArray("subtitles")
        val configurations = (0 until (subtitles?.length() ?: 0)).mapNotNull { subtitles?.optJSONObject(it) }.map {
            MediaItem.SubtitleConfiguration.Builder(Uri.parse(Link.resolve(it.optString("url"))))
                .setMimeType(MimeTypes.TEXT_VTT)
                .setLanguage(it.optString("language").takeIf { lang -> lang.isNotBlank() && lang != "und" })
                .setLabel("s${it.optInt("index")}")
                .setId("s${it.optInt("index")}")
                .build()
        }
        val item = MediaItem.Builder().setUri(url).setMimeType(mime).setSubtitleConfigurations(configurations).build()

        val http = DefaultHttpDataSource.Factory()
            .setUserAgent("SparrowTV/${BuildConfig.VERSION_CODE}")
            .setConnectTimeoutMs(15_000)
            .setReadTimeoutMs(30_000)
            .setAllowCrossProtocolRedirects(true)
        val created = ExoPlayer.Builder(this)
            .setMediaSourceFactory(DefaultMediaSourceFactory(DefaultDataSource.Factory(this, http)))
            .build()
        created.addListener(events)
        created.volume = if (muted) 0f else 1f
        created.trackSelectionParameters = created.trackSelectionParameters.buildUpon()
            .setTrackTypeDisabled(C.TRACK_TYPE_TEXT, subtitle == -1)
            .build()
        val start = (command.optDouble("position", 0.0) * 1000).toLong().coerceAtLeast(0)
        created.setMediaItem(item, start)
        created.prepare()
        // A phone that was paused sends it paused.
        created.playWhenReady = command.optBoolean("autoplay", true)
        player = created
        playerView.player = created
        report(force = true)
        Link.main.removeCallbacks(tick)
        Link.main.postDelayed(tick, 5_000)
    }

    private val events = object : Player.Listener {
        override fun onPlaybackStateChanged(state: Int) {
            val current = player ?: return
            if (state == Player.STATE_READY && !shown) {
                shown = true
                show(Screen.PLAYING)
                if (!current.playWhenReady) {
                    // Sent paused (autoplay off): say so, and keep the bar up.
                    pausedView.visibility = View.VISIBLE
                    showOverlay(stay = true)
                }
            }
            if (state == Player.STATE_ENDED) {
                report(force = true)
                // Not from inside the player's own callback.
                Link.main.post { if (player === current) finishPlaying() }
                return
            }
            report()
        }

        override fun onIsPlayingChanged(isPlaying: Boolean) {
            report()
            if (shown) {
                pausedView.visibility = if (player?.playWhenReady == false) View.VISIBLE else View.GONE
                if (player?.playWhenReady == false) showOverlay(stay = true)
            }
        }

        override fun onPlayWhenReadyChanged(playWhenReady: Boolean, reason: Int) {
            report()
            if (shown) {
                pausedView.visibility = if (!playWhenReady) View.VISIBLE else View.GONE
                showOverlay(stay = !playWhenReady)
            }
        }

        override fun onTracksChanged(tracks: Tracks) = applySubtitle()

        override fun onPlayerError(error: PlaybackException) {
            val text = (error.errorCodeName + ": " + (error.cause?.message ?: error.message ?: "")).take(190)
            Link.report(state("failed").put("error", text))
            val failed = player
            Link.main.post {
                if (player !== failed) return@post
                release()
                show(Screen.MESSAGE, getString(R.string.failed))
                messageUntil = System.currentTimeMillis() + 8_000
                Link.main.postDelayed(backToReady, 8_000)
            }
        }
    }

    /** The subtitle chosen on the phone, and only that one. */
    private fun applySubtitle() {
        val current = player ?: return
        val params = current.trackSelectionParameters
        if (subtitle == -1) {
            if (!params.disabledTrackTypes.contains(C.TRACK_TYPE_TEXT)) {
                current.trackSelectionParameters = params.buildUpon()
                    .clearOverridesOfType(C.TRACK_TYPE_TEXT)
                    .setTrackTypeDisabled(C.TRACK_TYPE_TEXT, true)
                    .build()
            }
            return
        }
        val wanted = "s$subtitle"
        for (group in current.currentTracks.groups) {
            if (group.type != C.TRACK_TYPE_TEXT) continue
            for (i in 0 until group.length) {
                val format = group.getTrackFormat(i)
                val matches = format.label == wanted || format.id == wanted || format.id?.endsWith(":$wanted") == true
                if (!matches) continue
                if (group.isTrackSelected(i) && !params.disabledTrackTypes.contains(C.TRACK_TYPE_TEXT)) return
                current.trackSelectionParameters = params.buildUpon()
                    .setTrackTypeDisabled(C.TRACK_TYPE_TEXT, false)
                    .setOverrideForType(TrackSelectionOverride(group.mediaTrackGroup, i))
                    .build()
                return
            }
        }
    }

    private fun state(name: String): JSONObject {
        val current = player
        val duration = current?.duration?.takeIf { it != C.TIME_UNSET && it > 0 }?.div(1000.0)
            ?: playing?.optDouble("duration", 0.0) ?: 0.0
        val position = current?.currentPosition?.div(1000.0) ?: playing?.optDouble("position", 0.0) ?: 0.0
        return JSONObject()
            .put("state", name)
            .put("position", position.coerceAtLeast(0.0))
            .put("duration", duration.coerceAtLeast(0.0))
            .put("subtitle", subtitle)
            .put("muted", muted)
            .put("session_id", sessionId)
    }

    /** On every change, and every 5 s while playing (force). */
    private fun report(force: Boolean = false) {
        val current = player ?: return
        val name = when {
            current.playbackState == Player.STATE_ENDED -> "ended"
            !shown -> "loading"
            current.playWhenReady -> "playing"
            else -> "paused"
        }
        val key = "$name/$subtitle/${current.volume}"
        if (!force && key == lastReport) return
        lastReport = key
        Link.report(state(name))
    }

    private fun finishPlaying() {
        release()
        render()
    }

    /** Back, Home, or the phone's Stop: say where it got to, then wait again. */
    private fun stop(report: Boolean, show: Boolean) {
        if (report && playing != null) Link.report(state("stopped"))
        release()
        if (show) render()
    }

    private fun release() {
        Link.main.removeCallbacks(tick)
        Link.main.removeCallbacks(hideOverlay)
        player?.removeListener(events)
        player?.release()
        player = null
        playerView.player = null
        playing = null
        shown = false
        overlay.visibility = View.GONE
        pausedView.visibility = View.GONE
        subtitlesAt(SUBTITLES_BOTTOM)
    }

    private fun loadPoster(path: String?) {
        poster.setImageDrawable(null)
        poster.visibility = View.GONE
        if (path == null) return
        val url = Link.resolve(path)
        val forSession = sessionId
        Thread {
            val bitmap = runCatching {
                val connection = URL(url).openConnection() as HttpURLConnection
                connection.connectTimeout = 8_000
                connection.readTimeout = 10_000
                try {
                    connection.inputStream.use { BitmapFactory.decodeStream(it) }
                } finally {
                    connection.disconnect()
                }
            }.getOrNull() ?: return@Thread
            Link.main.post {
                if (sessionId == forSession && screen == Screen.LOADING) {
                    poster.setImageBitmap(bitmap)
                    poster.visibility = View.VISIBLE
                }
            }
        }.start()
    }

    // ── The TV's remote ──────────────────────────────────────────────────────

    override fun dispatchKeyEvent(event: KeyEvent): Boolean {
        val current = player
        if (current == null || (screen != Screen.PLAYING && screen != Screen.LOADING)) return super.dispatchKeyEvent(event)
        val code = event.keyCode
        val handled = code in setOf(
            KeyEvent.KEYCODE_DPAD_CENTER, KeyEvent.KEYCODE_ENTER, KeyEvent.KEYCODE_NUMPAD_ENTER,
            KeyEvent.KEYCODE_MEDIA_PLAY_PAUSE, KeyEvent.KEYCODE_MEDIA_PLAY, KeyEvent.KEYCODE_MEDIA_PAUSE,
            KeyEvent.KEYCODE_SPACE, KeyEvent.KEYCODE_DPAD_LEFT, KeyEvent.KEYCODE_DPAD_RIGHT,
            KeyEvent.KEYCODE_MEDIA_REWIND, KeyEvent.KEYCODE_MEDIA_FAST_FORWARD, KeyEvent.KEYCODE_MEDIA_STOP,
            KeyEvent.KEYCODE_BACK, KeyEvent.KEYCODE_DPAD_UP, KeyEvent.KEYCODE_DPAD_DOWN,
        )
        if (!handled) return super.dispatchKeyEvent(event)
        if (event.action != KeyEvent.ACTION_DOWN) return true
        if (code == KeyEvent.KEYCODE_BACK || code == KeyEvent.KEYCODE_MEDIA_STOP) {
            stop(report = true, show = true)
            return true
        }
        if (!shown) return true
        when (code) {
            KeyEvent.KEYCODE_DPAD_CENTER, KeyEvent.KEYCODE_ENTER, KeyEvent.KEYCODE_NUMPAD_ENTER,
            KeyEvent.KEYCODE_MEDIA_PLAY_PAUSE, KeyEvent.KEYCODE_SPACE ->
                if (current.playWhenReady) current.pause() else current.play()
            KeyEvent.KEYCODE_MEDIA_PLAY -> current.play()
            KeyEvent.KEYCODE_MEDIA_PAUSE -> current.pause()
            KeyEvent.KEYCODE_DPAD_LEFT, KeyEvent.KEYCODE_MEDIA_REWIND -> seekBy(-10_000)
            KeyEvent.KEYCODE_DPAD_RIGHT, KeyEvent.KEYCODE_MEDIA_FAST_FORWARD -> seekBy(30_000)
        }
        showOverlay(stay = !current.playWhenReady)
        return true
    }

    private fun seekBy(ms: Long) {
        val current = player ?: return
        val end = current.duration.takeIf { it != C.TIME_UNSET } ?: Long.MAX_VALUE
        current.seekTo((current.currentPosition + ms).coerceIn(0, maxOf(0, end - 1_000)))
        report(force = true)
    }

    /** WebVTT cues sit on the last line, whatever the bottom padding fraction
     * says, so the subtitle view itself is lifted. */
    private fun subtitlesAt(dp: Int) {
        val px = (dp * resources.displayMetrics.density).toInt()
        playerView.subtitleView?.setPadding(0, 0, 0, px)
    }

    private fun showOverlay(stay: Boolean = false) {
        if (screen != Screen.PLAYING) return
        overlay.visibility = View.VISIBLE
        subtitlesAt(SUBTITLES_ABOVE_OVERLAY)
        drawTime()
        Link.main.removeCallbacks(clock)
        Link.main.post(clock)
        Link.main.removeCallbacks(hideOverlay)
        if (!stay) Link.main.postDelayed(hideOverlay, 3_000)
    }

    private fun drawTime() {
        val current = player ?: return
        val position = current.currentPosition.coerceAtLeast(0)
        val duration = current.duration.takeIf { it != C.TIME_UNSET && it > 0 }
            ?: (playing?.optDouble("duration", 0.0)?.times(1000))?.toLong() ?: 0
        timeView.text = if (duration > 0) "${clockText(position)} / ${clockText(duration)}" else clockText(position)
        bar.progress = if (duration > 0) ((position * 1000) / duration).toInt() else 0
    }

    private fun clockText(ms: Long): String {
        val seconds = ms / 1000
        val h = seconds / 3600
        val m = (seconds % 3600) / 60
        val s = seconds % 60
        return if (h > 0) "%d:%02d:%02d".format(h, m, s) else "%d:%02d".format(m, s)
    }

    // ── Screens ──────────────────────────────────────────────────────────────

    private fun submitAddress() {
        if (Link.setServer(address.text.toString())) {
            render()
        } else {
            findViewById<TextView>(R.id.setup_line).text = getString(R.string.setup_bad)
        }
    }

    private fun render() {
        if (player != null) return
        when {
            Link.server == null -> show(Screen.SETUP)
            System.currentTimeMillis() < messageUntil -> return
            !Link.welcomed -> show(Screen.STARTING, getString(if (Link.offline) R.string.offline else R.string.starting))
            Link.people.isEmpty() -> show(Screen.CONNECT)
            else -> show(Screen.READY)
        }
        if (screen == Screen.READY || screen == Screen.CONNECT) {
            Updater.maybe(this) { visible && player == null && (screen == Screen.READY || screen == Screen.CONNECT) }
        }
    }

    private fun show(next: Screen, text: String = "") {
        val leavingSetup = screen == Screen.SETUP && next != Screen.SETUP
        screen = next
        playerView.visibility = if (next == Screen.PLAYING) View.VISIBLE else View.GONE
        brand.visibility = if (next == Screen.PLAYING) View.GONE else View.VISIBLE
        connect.visibility = if (next == Screen.CONNECT) View.VISIBLE else View.GONE
        ready.visibility = if (next == Screen.READY) View.VISIBLE else View.GONE
        loading.visibility = if (next == Screen.LOADING) View.VISIBLE else View.GONE
        setup.visibility = if (next == Screen.SETUP) View.VISIBLE else View.GONE
        if (leavingSetup) {
            // The address field's keyboard otherwise stays up over the code.
            getSystemService(InputMethodManager::class.java)?.hideSoftInputFromWindow(window.decorView.windowToken, 0)
        }
        message.visibility = if (next == Screen.MESSAGE || next == Screen.STARTING) View.VISIBLE else View.GONE
        if (next != Screen.PLAYING) overlay.visibility = View.GONE
        status.visibility = if (Link.offline && Link.welcomed && next in setOf(Screen.CONNECT, Screen.READY)) View.VISIBLE else View.GONE
        when (next) {
            Screen.MESSAGE, Screen.STARTING -> message.text = text
            Screen.CONNECT -> {
                codeView.text = spaced(Link.code)
                val link = "${Link.server}/tv?code=${Link.code}"
                if (link != qrFor && Link.code.isNotEmpty()) {
                    qrFor = link
                    qr.setImageBitmap(Qr.bitmap(link))
                }
            }
            Screen.READY -> {
                peopleView.text = "Connected: ${names(Link.people)}"
                addView.text = if (Link.code.isNotEmpty()) "Add someone: ${spaced(Link.code)}" else ""
            }
            Screen.SETUP -> {
                if (address.text.isEmpty()) address.requestFocus()
            }
            else -> {}
        }
    }

    private fun spaced(code: String) = if (code.length == 6) code.substring(0, 3) + " " + code.substring(3) else code

    private companion object {
        const val SUBTITLES_BOTTOM = 40 // dp: clear of a TV's overscan.
        const val SUBTITLES_ABOVE_OVERLAY = 116 // dp: above the title and bar.
    }

    private fun names(list: List<String>) = when (list.size) {
        0 -> ""
        1 -> list[0]
        else -> list.dropLast(1).joinToString(", ") + " and " + list.last()
    }
}
