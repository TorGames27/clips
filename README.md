# clips · TorGames27

Saca solos los mejores momentos de los directos de Twitch de **TorGames27**, los pasa a vertical con subtítulos y los deja en la cola de Buffer para **TikTok** y **YouTube Shorts**.

Cada 3 horas GitHub Actions (cada directo pendiente se procesa en su propia máquina, **todos a la vez**, y cada clip entra en Buffer en cuanto está listo):

1. Comprueba si hay un directo nuevo **terminado** (si estás en directo, espera).
2. Busca unos 40 momentos candidatos por lo que dices, el audio y el chat, y **lee la pantalla del juego** alrededor de cada uno (OCR): detecta tus kills y derribos, las del equipo en el kill feed, tus muertes ("Has quedado en el puesto…", "Te ha eliminado…") y las victorias, y descarta lobby, tienda y menús. Además descarga el audio del VOD y el chat, transcribe rápido todo lo que dices y puntúa cada segundo: lo que dices (kills, muertes, victorias, risas, sustos: "le he matado", "me han matado", "jajaja", "madre mía"…), que haya conversación alrededor (para que el clip tenga sentido), picos de volumen, el chat y los clips de tus viewers. Con `ANTHROPIC_API_KEY`, Claude lee la transcripción de los mejores candidatos y elige los que se entienden solos.
3. Descarga en 1080p unos 80 s alrededor de **cada momento destacado** (máximo 16 por directo y sin mínimo: si no hay nada bueno, no sale nada).
4. Separa tu voz del sonido del juego (Demucs) y lo vuelve a mezclar con el juego más bajo, que además se aparta cuando hablas.
5. Elige dónde cortar para no partir una frase, una kill o una muerte: empieza en una pausa antes de una frase y acaba cuando la acción se ha calmado y has terminado de hablar (máx. 58 s).
6. Hace **zoom** sobre el juego en el momento clave (la kill, la muerte…) y en tus reacciones más fuertes. Lo pasa a 1080×1920: el juego en el centro, fondo desenfocado, el nombre del juego y `twitch.tv/TorGames27` arriba, y subtítulos palabra a palabra (Whisper `large-v3-turbo` sobre tu voz ya separada). Antes de montar el vídeo, Claude lee el clip: descarta los que no se entienden o son relleno y corrige las palabras mal oídas.
7. Título, descripción y hashtags: con Claude si pones `ANTHROPIC_API_KEY`; si no, con una plantilla.
8. Sube el vídeo a `clips/` y lo pone en cola en Buffer, en **TikTok y en YouTube**. Mantiene como mucho 9 programados por canal (el plan gratis de Buffer permite 10) y el resto espera su turno en `state/state.json`. **Nunca repite un momento en la misma plataforma**: lleva la cuenta de qué se ha mandado a cada una.
9. Borra del repo los vídeos que se pusieron en cola hace más de 21 días.

Ritmo: **4 al día en TikTok** y **2 al día en YouTube** (son las horas del horario de cada canal en Buffer).

## Puesta en marcha

1. **Twitch · guardar los directos**: Panel de control del creador › Configuración › Directo › *Guardar emisiones anteriores* activado.
2. **Twitch · app de desarrollador**: en <https://dev.twitch.tv/console/apps> › *Registrar tu aplicación* (nombre `torgames-clips`, URL de redirección `http://localhost`, categoría *Analytics Tool*, cliente *Confidencial*). Copia el **Client ID** y genera un **Client Secret**.
3. **Buffer (cuenta de gaming)**:
   - Crea una clave en <https://publish.buffer.com/settings/api>.
   - En el horario de publicación pon **4 horas al día en TikTok** y **2 al día en YouTube**. Los clips se publican en esos huecos.
4. **GitHub**: crea el repositorio **público** `TorGames27/clips`. Tiene que ser público porque Buffer descarga los vídeos desde `raw.githubusercontent.com`. Sube estos archivos.
5. **Secretos** (repo › Settings › Secrets and variables › Actions › *New repository secret*):

   | Nombre | Valor |
   |---|---|
   | `TWITCH_CLIENT_ID` | Client ID del paso 2 |
   | `TWITCH_CLIENT_SECRET` | Client Secret del paso 2 |
   | `BUFFER_API_KEY` | Clave del paso 3 (la de la cuenta **de gaming**) |
   | `ANTHROPIC_API_KEY` | Opcional, para títulos y hashtags hechos por IA |
   | `DISCORD_WEBHOOK_URL` | Opcional. Webhook de #clips-y-momentos: cuando un clip sale en TikTok o YouTube se anuncia en Discord |

6. **Primera prueba**: pestaña *Actions* › *Clips de Twitch -> TikTok y YouTube* › *Run workflow*.

## Ajustes (`config.json`)

| Clave | Para qué |
|---|---|
| `max_clips_per_stream` / `min_clips_per_stream` | Máximo por directo; el mínimo solo se usa si Claude no está disponible |
| `min_score` | Listón para que un momento cuente como destacado (más alto = más exigente) |
| `youtube_share` | Parte de los clips que va también a YouTube (1 = todos) |
| `clip_before_s` / `clip_after_s` | Duración orientativa antes y después del pico; el corte real se ajusta a pausas y a la acción |
| `min_gap_s` | Separación mínima entre dos clips del mismo directo |
| `skip_start_s` | Ignora los primeros 2 min (pantalla de inicio) |
| `max_queued` | Máximo de posts programados por canal en Buffer |
| `base_hashtags` | Hashtags que van siempre |
| `whisper_model` | `large-v3-turbo` (subtítulos) |
| `scan_model` | `small` (lectura rápida de todo el directo para elegir momentos) |

Para probarlo en local con un vídeo tuyo, sin publicar nada:

```
pip install -r requirements.txt
python tools/pipeline.py local mi_directo.mp4
```

Fuente Inter (SIL Open Font License 1.1).
