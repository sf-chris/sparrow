package com.streamsparrow.tv

import android.app.Application

class SparrowApp : Application() {
    override fun onCreate() {
        super.onCreate()
        Link.init(this)
    }
}
