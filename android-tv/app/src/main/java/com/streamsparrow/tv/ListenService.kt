package com.streamsparrow.tv

import android.app.Notification
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.Service
import android.content.Context
import android.content.Intent
import android.os.Build
import android.os.IBinder

/** Keeps the line to Sparrow open while the app isn't on screen, so a phone
 * can start something on the TV at any time. */
class ListenService : Service() {
    override fun onCreate() {
        super.onCreate()
        Link.init(this)
        runCatching { startForeground(1, notification()) }
    }

    override fun onStartCommand(intent: Intent?, flags: Int, startId: Int): Int {
        Link.ensure()
        return START_STICKY
    }

    override fun onBind(intent: Intent?): IBinder? = null

    private fun notification(): Notification {
        val builder = if (Build.VERSION.SDK_INT >= 26) {
            val manager = getSystemService(NotificationManager::class.java)
            manager.createNotificationChannel(
                NotificationChannel("listen", getString(R.string.app_name), NotificationManager.IMPORTANCE_MIN),
            )
            Notification.Builder(this, "listen")
        } else {
            @Suppress("DEPRECATION")
            Notification.Builder(this).setPriority(Notification.PRIORITY_MIN)
        }
        return builder
            .setSmallIcon(R.drawable.ic_notify)
            .setContentTitle(getString(R.string.app_name))
            .setContentText(getString(R.string.listening))
            .setOngoing(true)
            .build()
    }

    companion object {
        fun start(context: Context) {
            val intent = Intent(context, ListenService::class.java)
            // Refused from the background on newer Android; the activity and
            // the boot/update receivers are allowed to start it.
            runCatching {
                if (Build.VERSION.SDK_INT >= 26) context.startForegroundService(intent) else context.startService(intent)
            }
        }
    }
}
