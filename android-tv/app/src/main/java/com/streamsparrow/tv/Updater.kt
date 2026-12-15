package com.streamsparrow.tv

import android.app.PendingIntent
import android.content.BroadcastReceiver
import android.content.Context
import android.content.Intent
import android.content.pm.PackageInstaller
import android.os.Build
import java.io.File

/**
 * The app keeps itself up to date from the server it's connected to: when it's
 * open and idle, at most every few hours, it asks for the server's version and
 * hands a newer one to Android, which asks on screen before installing.
 */
object Updater {
    private const val EVERY_MS = 3 * 3600 * 1000L
    private var checked = 0L
    @Volatile private var busy = false

    /** Main thread. [idle] is asked again just before installing. */
    fun maybe(context: Context, idle: () -> Boolean) {
        val base = Link.server ?: return
        val now = System.currentTimeMillis()
        if (busy || now - checked < EVERY_MS) return
        checked = now
        busy = true
        val app = context.applicationContext
        Thread {
            try {
                val reply = Api.call(base, "GET", "/api/v1/tv/app")
                val version = reply.optInt("version", 0)
                val url = reply.optString("url")
                if (version > BuildConfig.VERSION_CODE && url.isNotEmpty()) {
                    val file = File(app.cacheDir, "sparrow-tv-update.apk")
                    Api.download(Link.resolve(url), file)
                    Link.main.post {
                        if (idle()) Thread { runCatching { install(app, file) } }.start()
                        else checked = 0 // Try again next time it's idle.
                    }
                }
            } catch (e: Exception) {
                // Next time.
            } finally {
                busy = false
            }
        }.start()
    }

    private fun install(context: Context, file: File) {
        val installer = context.packageManager.packageInstaller
        val params = PackageInstaller.SessionParams(PackageInstaller.SessionParams.MODE_FULL_INSTALL)
        params.setAppPackageName(context.packageName)
        val id = installer.createSession(params)
        installer.openSession(id).use { session ->
            session.openWrite("sparrow-tv", 0, file.length()).use { out ->
                file.inputStream().use { it.copyTo(out) }
                session.fsync(out)
            }
            val flags = PendingIntent.FLAG_UPDATE_CURRENT or
                (if (Build.VERSION.SDK_INT >= 31) PendingIntent.FLAG_MUTABLE else 0)
            val result = PendingIntent.getBroadcast(context, id, Intent(context, InstallReceiver::class.java), flags)
            session.commit(result.intentSender)
        }
    }
}

/** Android's answer about an update: show its own "Install?" when it asks. */
class InstallReceiver : BroadcastReceiver() {
    override fun onReceive(context: Context, intent: Intent) {
        if (intent.getIntExtra(PackageInstaller.EXTRA_STATUS, -999) != PackageInstaller.STATUS_PENDING_USER_ACTION) return
        @Suppress("DEPRECATION")
        val confirm = intent.getParcelableExtra<Intent>(Intent.EXTRA_INTENT) ?: return
        confirm.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)
        runCatching { context.startActivity(confirm) }
    }
}
