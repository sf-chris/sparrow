package com.streamsparrow.tv

import android.content.Context
import android.graphics.Typeface
import android.view.View
import android.view.ViewGroup
import android.widget.TextView

/** Archivo, the web app's type, by weight (a TextView's tag: 400, 600, 800). */
object Fonts {
    private val cache = mutableMapOf<String, Typeface>()

    fun get(context: Context, weight: String): Typeface = cache.getOrPut(weight) {
        runCatching { Typeface.createFromAsset(context.assets, "fonts/archivo-$weight.ttf") }
            .getOrDefault(Typeface.DEFAULT)
    }

    fun apply(view: View) {
        if (view is TextView) {
            val weight = (view.tag as? String)?.takeIf { it in setOf("400", "600", "800") } ?: "400"
            view.typeface = get(view.context, weight)
        }
        if (view is ViewGroup) for (i in 0 until view.childCount) apply(view.getChildAt(i))
    }
}
