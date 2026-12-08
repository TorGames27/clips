# clips · TorGames27

Saca solos los mejores momentos de los directos de Twitch de **TorGames27**, los pasa a vertical con subtítulos y los deja en la cola de Buffer para **TikTok** y **YouTube Shorts**.

Cada 3 horas GitHub Actions:

1. Comprueba si hay un directo nuevo **terminado** (si estás en directo, espera).
2. Descarga solo el audio del VOD y el chat, y puntúa cada segundo: picos de chat y risas ("jaja", "xd", "clip"…), picos de volumen y los clips que hayan hecho tus viewers.
3. Descarga en 1080p solo los ~40 s de cada momento (6 por directo).
4. Lo pasa a 1080×1920: el juego en el centro, fondo desenfocado, el nombre del juego y `twitch.tv/TorGames27` arriba, y subtítulos palabra a palabra (Whisper).
5. Título, descripción y hashtags: con Claude si pones `ANTHROPIC_API_KEY`; si no, con una plantilla.
6. Sube el vídeo a `clips/` y lo añade a la cola de Buffer de los dos canales. Mantiene como mucho 8 programados por canal (el plan gratis de Buffer permite 10) y el resto espera en `state/state.json`.
7. Borra del repo los vídeos que se pusieron en cola hace más de 21 días.

Al ritmo de **2 clips al día**, 6 clips por directo dan para 3 días.

## Puesta en marcha

1. **Twitch · guardar los directos**: Panel de control del creador › Configuración › Directo › *Guardar emisiones anteriores* activado.
2. **Twitch · app de desarrollador**: en <https://dev.twitch.tv/console/apps> › *Registrar tu aplicación* (nombre `torgames-clips`, URL de redirección `http://localhost`, categoría *Analytics Tool*, cliente *Confidencial*). Copia el **Client ID** y genera un **Client Secret**.
3. **Buffer (cuenta de gaming)**:
   - Crea una clave en <https://publish.buffer.com/settings/api>.
   - En el horario de publicación de **TikTok** y de **YouTube** deja **2 horas al día**, por ejemplo 14:00 y 20:00. Los clips se publican en esos huecos.
4. **GitHub**: crea el repositorio **público** `TorGames27/clips`. Tiene que ser público porque Buffer descarga los vídeos desde `raw.githubusercontent.com`. Sube estos archivos.
5. **Secretos** (repo › Settings › Secrets and variables › Actions › *New repository secret*):

   | Nombre | Valor |
   |---|---|
   | `TWITCH_CLIENT_ID` | Client ID del paso 2 |
   | `TWITCH_CLIENT_SECRET` | Client Secret del paso 2 |
   | `BUFFER_API_KEY` | Clave del paso 3 (la de la cuenta **de gaming**) |
   | `ANTHROPIC_API_KEY` | Opcional, para títulos y hashtags hechos por IA |

6. **Primera prueba**: pestaña *Actions* › *Clips de Twitch -> TikTok y YouTube* › *Run workflow*.

## Ajustes (`config.json`)

| Clave | Para qué |
|---|---|
| `clips_per_stream` | Clips por directo (6) |
| `clip_before_s` / `clip_after_s` | Segundos antes y después del pico (28 + 14 ≈ 42 s) |
| `min_gap_s` | Separación mínima entre dos clips del mismo directo |
| `skip_start_s` | Ignora los primeros 2 min (pantalla de inicio) |
| `max_queued_per_channel` | Máximo de posts programados por canal en Buffer |
| `base_hashtags` | Hashtags que van siempre |
| `whisper_model` | `medium` (más preciso, por defecto) o `small` (más rápido) |

Para probarlo en local con un vídeo tuyo, sin publicar nada:

```
pip install -r requirements.txt
python tools/pipeline.py local mi_directo.mp4
```

Fuente Inter (SIL Open Font License 1.1).
