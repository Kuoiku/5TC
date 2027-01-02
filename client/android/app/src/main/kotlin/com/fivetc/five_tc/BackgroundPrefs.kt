package com.fivetc.five_tc

import android.content.Context

object BackgroundPrefs {
    private const val PREFS = "5tc-background"
    private const val KEY = "enabled"

    fun enabled(context: Context): Boolean {
        return context.getSharedPreferences(PREFS, Context.MODE_PRIVATE).getBoolean(KEY, false)
    }

    fun setEnabled(context: Context, enabled: Boolean) {
        context.getSharedPreferences(PREFS, Context.MODE_PRIVATE).edit().putBoolean(KEY, enabled).apply()
    }
}
