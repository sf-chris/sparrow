package com.streamsparrow.tv

import android.content.BroadcastReceiver
import android.content.Context
import android.content.Intent

/** After the TV starts, and after an update, listen again; an update also
 * brings the app back, since it's only offered while the app is open. */
class StartReceiver : BroadcastReceiver() {
    override fun onReceive(context: Context, intent: Intent) {
        Link.init(context)
        ListenService.start(context)
        if (intent.action == Intent.ACTION_MY_PACKAGE_REPLACED) {
            runCatching {
                context.startActivity(
                    Intent(context, MainActivity::class.java).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK),
                )
            }
        }
    }
}
