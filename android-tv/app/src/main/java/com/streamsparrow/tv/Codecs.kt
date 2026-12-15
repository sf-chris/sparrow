package com.streamsparrow.tv

import android.media.MediaCodecInfo
import android.media.MediaCodecList
import android.os.Build
import org.json.JSONArray
import org.json.JSONObject

/** What this TV plays well: the server sends a file as it is when it can. */
object Codecs {
    private val names = linkedMapOf(
        "video/avc" to "h264",
        "video/hevc" to "hevc",
        "video/x-vnd.on2.vp9" to "vp9",
        "video/av01" to "av1",
    )

    fun video(): List<String> {
        val found = mutableSetOf("h264")
        val codecs = runCatching { MediaCodecList(MediaCodecList.REGULAR_CODECS).codecInfos }.getOrDefault(emptyArray())
        for (info in codecs) {
            if (info.isEncoder || !hardware(info)) continue
            for (type in info.supportedTypes) names[type.lowercase()]?.let { found.add(it) }
        }
        return names.values.filter { it in found }
    }

    /** Software decoders exist for everything, and can't keep up on a TV. */
    private fun hardware(info: MediaCodecInfo): Boolean {
        if (Build.VERSION.SDK_INT >= 29) return info.isHardwareAccelerated
        val name = info.name.lowercase()
        return !(name.startsWith("omx.google.") || name.startsWith("c2.android.") || name.contains(".sw."))
    }

    fun abilities(): JSONObject = JSONObject()
        .put("video", JSONArray(video()))
        .put("model", "${Build.MANUFACTURER} ${Build.MODEL}".trim())
        .put("app", BuildConfig.VERSION_CODE)
}
