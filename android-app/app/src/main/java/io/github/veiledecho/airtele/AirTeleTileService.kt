package io.github.veiledecho.airtele

import android.content.Intent
import android.service.quicksettings.Tile
import android.service.quicksettings.TileService
import androidx.core.content.ContextCompat

class AirTeleTileService : TileService() {
    override fun onStartListening() {
        super.onStartListening()
        qsTile?.state = if (GestureService.isRunning) Tile.STATE_ACTIVE else Tile.STATE_INACTIVE
        qsTile?.updateTile()
    }

    override fun onClick() {
        super.onClick()
        if (GestureService.isRunning) {
            stopService(Intent(this, GestureService::class.java))
        } else {
            val pin = getSharedPreferences("airtele", MODE_PRIVATE).getString("pin", "") ?: ""
            if (pin.length >= 6) {
                val intent = Intent(this, GestureService::class.java)
                    .setAction(GestureService.ACTION_START)
                    .putExtra(GestureService.EXTRA_PIN, pin)
                try {
                    ContextCompat.startForegroundService(this, intent)
                } catch (_: SecurityException) {
                    // Android only allows camera foreground services when camera access is eligible.
                }
            }
        }
        qsTile?.state = if (GestureService.isRunning) Tile.STATE_ACTIVE else Tile.STATE_INACTIVE
        qsTile?.updateTile()
    }
}
