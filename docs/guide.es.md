# Guía de Jellywheel

[English](guide.md) · **Español** · [Volver al README](../README.es.md)

- [Elegir la música](#elegir-la-música)
- [Qué cambia en el reproductor](#qué-cambia-en-el-reproductor)
- [Cómo calcula el espacio](#cómo-calcula-el-espacio)
- [Detener, desconectar y expulsar](#detener-desconectar-y-expulsar)
- [Podcasts y audiolibros](#podcasts-y-audiolibros)
- [Videoclips](#videoclips)
- [Problemas y soluciones](#problemas-y-soluciones)
- [Comprobar la descarga](#comprobar-la-descarga)
- [Dónde se guarda cada cosa](#dónde-se-guarda-cada-cosa)

## Elegir la música

Cada reproductor toma su música de un solo lugar a la vez: **Listas de Jellyfin** o **Carpetas de este computador** (en la
ventana, bajo **De dónde sale la música**). Reproductores distintos pueden usar lugares distintos. Cambiarlo pide
confirmación, porque la siguiente sincronización deja solo lo elegido en el lugar nuevo; lo que tenías elegido en el otro
se guarda por si vuelves.

### Desde carpetas

Marcas artistas (las carpetas de arriba de tu carpeta de música), álbumes (las carpetas que tienen adentro) y las listas
`.m3u` y `.m3u8` que haya en cualquier parte de ella.

- Un artista o un álbum marcado incluye las canciones que le agregues después. Si desmarcas un álbum de un artista
  marcado, los demás quedan marcados uno por uno, así que un álbum nuevo de ese artista no entra solo.
- Una lista llega al reproductor como lista, en su orden y con sus canciones, aunque sus carpetas no estén marcadas. Las
  canciones que nombra y no están en tu carpeta de música se saltan.
- No sincroniza si una carpeta o una lista marcada ya no está o no tiene canciones (la ventana la muestra y ofrece
  quitarla), o si saldría más de la mitad del reproductor porque falta la mayoría de los archivos marcados.

### Desde Jellyfin

Marcas listas y, si quieres, los favoritos de Jellyfin. **Todas las listas** incluye los favoritos y
las que crees después.

- **Los archivos se leen de este computador, no se descargan de Jellyfin.** La carpeta de la música tiene que tener las
  mismas carpetas y nombres de archivo que la biblioteca de Jellyfin: así se reconoce cada canción. Puede ser una carpeta
  local o una unidad de red.
- Las reproducciones y los favoritos del iPod vuelven a Jellyfin en cada sincronización, y los de Jellyfin van al iPod.
- No sincroniza si no se puede llegar a Jellyfin, o si se borró una lista elegida. La ventana muestra su nombre y ofrece
  quitarla, o usar la nueva si creaste otra con el mismo nombre.
- La clave de API se guarda en un archivo de este computador, sin cifrar. Jellyfin les da a estas claves control total del
  servidor: crea una solo para Jellywheel, para poder revocarla aparte.

## Qué cambia en el reproductor

- Las canciones que el reproductor puede tocar se copian tal cual. Las que no tienen pérdida (FLAC, ALAC) por lo general se
  convierten a MP3 V0; la ventana muestra qué va a pasar en **Cómo se calcula**. Los archivos WMA no se copian, y te dice
  cuántos son.
- En un iPod, las canciones entran a la base de datos de Apple. Rockbox también las ve.
- Si Rockbox lleva un registro de reproducciones, las que duraron al menos la mitad de la canción, o 4 minutos, se suman a
  las del iPod, y el registro se vacía.
- En un iPod se agregan cinco listas inteligentes, que él mismo mantiene al día y llevan nombres en inglés: Recently Added,
  Most Played, Recently Played, Never Played y Not Heard in a While. Si tienes una con el mismo nombre, se queda como está.
- Los archivos y las listas que tú copiaste al reproductor nunca se cambian ni se borran. Si uno se llama igual que una
  canción o una lista que elijas, se usa el tuyo, y la vista previa lo dice.
- **Las carátulas** salen de la carpeta del álbum (`cover`, `folder` o `front`, en `.jpg`, `.jpeg` o `.png`) o, si no hay,
  de la imagen que trae la primera canción del álbum. Las imágenes que solo tiene Jellyfin no se usan.
- Se agregan dos carpetas ocultas: `.musicsync` (la configuración y lo que se copió) y, si usas videos, podcasts o
  audiolibros, `.jellywheel`.
- Qué se borra está explicado en [el README](../README.es.md#antes-de-sincronizar-qué-borra).

## Cómo calcula el espacio

Los números son estimaciones (≈), hechas con las mismas cuentas que usa la sincronización:

- una canción que se copia tal cual cuenta su archivo; una que se convierte, su duración a la tasa del MP3;
- más su carátula, la de los menús del iPod y su parte de la base de datos;
- una canción que está en dos listas cuenta una vez.

**Espacio para la música** es el disco, menos una reserva (1 GB en un iPod), menos lo que no es música de Jellywheel. Se
mide cuando el reproductor está conectado y se recuerda, así que puedes elegir con el reproductor desconectado.

Si la música no cabe, no se cambia nada. **Con el reproductor casi lleno, un cambio puede pedir dos sincronizaciones**,
porque las canciones nuevas se escriben antes de quitar las viejas: sincroniza una vez después de desmarcar, y otra después
de marcar las nuevas.

## Detener, desconectar y expulsar

**Detener** termina la sincronización con cuidado. Lo copiado se queda, y la siguiente copia el resto.

**No desconectes el iPod mientras se sincroniza.** Si pasa, conéctalo otra vez y sincroniza: sigue con lo que falta.
Mientras sincroniza, Jellywheel le pide al computador que no se suspenda. En un portátil, no cierres la tapa: un Mac se
suspende igual.

Al terminar expulsa el reproductor, salvo que apagues **Expulsar al terminar**. En Rockbox, la pantalla de USB sigue hasta
que desconectas el cable, aunque ya esté expulsado: cuando Jellywheel dice que se puede, desconéctalo.

## Podcasts y audiolibros

**Es nuevo.** En un iPod Video real (5G, en Linux) se copiaron dos episodios de podcast desde Audiobookshelf, se
reprodujeron en ProkBox y el firmware de Apple los mostró con su portada. Uno se oyó hasta el final en el firmware de Apple: la siguiente
sincronización lo quitó, lo marcó como terminado en Audiobookshelf y puso el que seguía. Usar una carpeta y los audiolibros
solo se han probado en iPods simulados. La sección está apagada hasta que enciendas
**Copiar podcasts y audiolibros**. Van después de la música, así que el reproductor también necesita tener música elegida.

Salen de uno de dos lugares. Jellywheel no descarga podcasts de internet por su cuenta.

| | Audiobookshelf | Una carpeta de este computador |
|---|---|---|
| Podcasts | los episodios más recientes sin terminar de cada uno que marques: 3, o el número que elijas | todos los episodios de la carpeta |
| Audiolibros | los que marques, enteros | los que marques, enteros |
| Lo que terminas | sale solo y queda marcado como terminado en Audiobookshelf | se queda hasta que lo quites |

[Audiobookshelf](https://www.audiobookshelf.org) es un servidor gratuito para tus propios podcasts y audiolibros, que
recuerda lo que ya oíste. Las opciones automáticas lo necesitan.

### Configurar Audiobookshelf

1. En Audiobookshelf, ve a Configuración → Claves API y crea una clave para tu propio usuario: lo que terminas se marca en
   el usuario dueño de la clave.
2. En las **Preferencias** de Jellywheel, escribe la dirección del servidor y la clave, oprime **Probar** y luego **Guardar**.
3. En la página del reproductor, enciende **Copiar podcasts y audiolibros** y marca los tuyos.

<img src="../data/screenshots/8-audiobookshelf-es.png" width="460" alt="Preferencias: la dirección y la clave de API de Audiobookshelf y, debajo, las carpetas de podcasts y de audiolibros">

Jellywheel solo lee tu biblioteca y marca lo que terminas: nunca borra ni cambia nada más en el servidor. Los archivos se descargan
del servidor, así que no necesitas su carpeta. La clave se guarda en este computador, sin cifrar.

### Usar una carpeta

Elige en **Preferencias** una carpeta de podcasts, una de audiolibros o las dos, y oprime **Guardar**. Jellywheel solo las lee.

```
Podcasts/                     Audiolibros/
  Un podcast/                   Un libro.m4b
    Episodio 1.mp3              Un autor/
    Episodio 2.mp3                Otro libro/
                                    01.mp3
                                    02.mp3
```

Cada carpeta es un podcast o un libro, y un archivo suelto también. Los libros pueden ir además dentro de una carpeta con su
autor. Un libro de varios discos puede tener una carpeta para cada uno (`CD 1`, `CD 2`).

### Dónde aparecen

- **En un iPod con el firmware de Apple:** en sus menús de podcasts y de audiolibros, no entre las canciones.
- **Con [ProkBox5g](https://github.com/prokbox/prokbox5g):** también en sus menús Podcasts y Audiobooks. Es la misma copia.
- **Con Rockbox:** no tiene menús para ellos. Los archivos dicen `Podcast` o `Audiobook` como género.
- **En un reproductor que funciona como memoria USB:** en las carpetas `Podcasts` y `Audiobooks`, con una carpeta por
  podcast o libro.

Los archivos MP3 y AAC (`.mp3`, `.m4a`, `.m4b`) por lo general van tal cual, y casi todos los demás formatos se convierten
a MP3. Lo que no cabe se deja por fuera; un libro va entero o no va. Si detienes la sincronización
o el servidor deja de responder a mitad de un libro, lo copiado se queda y la siguiente sincronización agrega el resto.

### Cuándo sale algo

Solo sale lo que copió Jellywheel, y nunca por viejo:

- **Con los dos:** cuando lo desmarcas. Si pasas al otro lugar, lo que venía del primero sale cuando hayas marcado algo en
  el nuevo.
- **Con Audiobookshelf:** cuando lo terminas, en el reproductor o allá, cuando episodios más nuevos lo sacan del número
  que elegiste (espera a que el nuevo ya esté en el reproductor o, si no caben los dos, listo para copiarse: si esa copia se corta, llega en la siguiente sincronización) o cuando allá se borra un episodio que no has empezado. Un episodio que ya empezaste se queda hasta que lo termines. Un libro de varios archivos está terminado
  cuando los oíste todos.
- **Con una carpeta:** cuando borras un episodio de la carpeta de su podcast. Para quitar un podcast o un libro entero,
  desmárcalo antes de borrarlo.

**Si Audiobookshelf o la carpeta no se pueden leer, o están vacíos, no sale nada.** Pasa lo mismo si un podcast o un libro
que marcaste ya no está: la ventana lo muestra, y nada de esto se sincroniza hasta que oprimas **Quitar**. Apagar el
interruptor deja en el reproductor lo que ya se copió.

### Para que cuente lo que oyes en ProkBox5g o Rockbox

Esos dos solo anotan lo que oyes si su registro de reproducción está encendido, y viene apagado. **Mientras esté apagado,
los episodios que termines ahí no salen solos**; igual puedes marcarlos como terminados en Audiobookshelf. El firmware de
Apple no necesita nada.

- **ProkBox5g:** no tiene un menú para esto. Abre `.rockbox/config.cfg` en el iPod con un editor de texto y deja la línea
  `play log: on`. Después reinicia el iPod.
- **Rockbox:** Settings → Playback Settings → Logging, o la misma línea.

Un episodio o un archivo de un libro cuenta como terminado al 90 % si le faltan 10 minutos o menos, o en su último minuto
si dura 10 minutos o más.

## Videoclips

Solo para reproductores que toman su música de Jellyfin, y para iPods que reproducen video. La sección **Videos** está
apagada hasta que enciendas **Copiar videos**. Marcas listas de video y, si quieres, los videos favoritos de algunas
bibliotecas.

- Después de la música, cada video se convierte a 320×240 y se copia a la carpeta `Music Videos` del reproductor. Ahí los
  encuentra un firmware que reproduce videos desde carpetas, como [ProkBox5g](https://github.com/prokbox/prokbox5g) en el
  iPod Video. **El firmware de Apple no los ve ahí.**
- Cada lista de video que marcaste se escribe además en la carpeta `Video Playlists` del reproductor, en el orden de
  Jellyfin. Un firmware que no conozca esa carpeta la ignora; los videos funcionan igual. Todavía ningún firmware
  publicado la lee. Si cambias a mano uno de esos archivos, desde ahí es tuyo: Jellywheel no lo vuelve a tocar, y
  escribe el suyo al lado, con un número.
- Si apagas **Copiar videos**, los videos y las listas que ya están en el reproductor se quedan ahí.
- Con **También en el firmware de Apple**, van en cambio a la base de datos de Apple, y aparecen en Videos → Videos
  musicales.
- Los videos convertidos se guardan en el computador, hasta 5 GB, para no convertirlos otra vez.
- Solo se quitan los videos que copió Jellywheel. Los que no caben se dejan por fuera.
- A diferencia de las canciones, un video que no está en tus carpetas se descarga de Jellyfin.

## Problemas y soluciones

### El reproductor no aparece

- Espera unos segundos y prueba con otro cable u otro puerto USB. La pantalla del iPod debe decir que está conectado.
- Tiene que aparecer como disco en tu administrador de archivos. Si iTunes lo expulsa, abre iTunes, selecciona el iPod,
  enciende **Habilitar uso como disco** («Enable disk use») y luego cierra iTunes.
- **En Windows y Linux** no se puede usar un iPod formateado en un Mac (HFS+). Restaurarlo con iTunes en Windows le cambia
  el formato y **borra todo lo que tiene**.
- **En un Mac**, hay personas que reportan que las versiones recientes de macOS no montan los iPods viejos. Cuando agregas
  el reproductor u oprimes Sincronizar ahora, Jellywheel intenta montarlo, y puede pedirte la contraseña de administrador
  para hacerlo. Nunca la pide solo porque lo conectaste.

### Pide el número de modelo del iPod

El iPod classic y el nano de 3.ª y 4.ª generación pueden necesitarlo, porque su base de datos va firmada. El número está en
el mismo iPod, en Ajustes → Acerca de (por ejemplo, MC297). Escríbelo en **Número de modelo del iPod**, en la página del
reproductor: el campo aparece cuando el iPod no dice qué modelo es.

### No sincroniza al conectarlo

- El ícono de la bandeja tiene que estar corriendo: es el que sincroniza. Abrir la ventana lo enciende.
- Revisa **Sincronizar al conectar** en ese reproductor.
- En Windows y macOS, un reproductor cuya primera sincronización no ha terminado bien no se sincroniza solo: abre la
  ventana, oprime **Sincronizar ahora** y acepta la vista previa.

### La música del iPod quedó mal

**Revisar el iPod**, en el menú del ícono, mira su base de datos y sus archivos sin cambiar nada. En el computador se
guardan las últimas cinco copias distintas de su base de datos. Para verlas, y para devolver una, en Linux desde la carpeta
de Jellywheel:

```bash
python3 -m jellywheel musicsync ipod-restore "nombre del iPod"
python3 -m jellywheel musicsync ipod-restore "nombre del iPod" "nombre de la copia"
```

Esto devuelve la lista de las canciones, no las canciones. Después, sincroniza otra vez.

### ProkBox5g muestra un nombre de cuatro letras en 0:00

Pasa si oprimes reproducir justo después de que una sincronización quitó el episodio que estaba sonando: ProkBox5g todavía lo
recuerda, pero el archivo ya no está. Reinicia el iPod (mantén oprimidos Menú y el botón central hasta que la pantalla se apague).

### En un Mac, la ventana tarda mucho en aparecer

Se vio en un Mac sin tarjeta gráfica, una máquina virtual: 20 segundos. Sal de Jellywheel y ábrelo desde la Terminal, para que
dibuje sin la tarjeta: `GSK_RENDERER=cairo /Applications/Jellywheel.app/Contents/MacOS/Jellywheel`. Si es un Mac normal,
[cuéntanos](https://github.com/techthropic/jellywheel/issues/new/choose).

### Reportar un problema

Abre un [reporte](https://github.com/techthropic/jellywheel/issues/new/choose) y agrega el registro (**Registro**, en el
menú de la ventana). Está en inglés, salvo algunos errores, que salen en el idioma de la ventana. **Léelo antes de compartirlo**: puede traer nombres de canciones, listas y
carpetas, y la dirección de tu servidor.

## Comprobar la descarga

La página de versiones trae el SHA-256 de cada archivo. Calcula el de tu copia y compáralos: tienen que ser iguales.

```powershell
# Windows, en PowerShell, desde la carpeta de la descarga
Get-FileHash .\Jellywheel-Setup-<version>.exe
```

```bash
# macOS, en Terminal, desde la carpeta de la descarga
shasum -a 256 Jellywheel-<version>-arm64.dmg
```

## Dónde se guarda cada cosa

Nada de esto se borra al desinstalar, para poder usarlo otra vez. **`music-sync` tiene la clave de API de Jellyfin, y
`jellywheel`, la de Audiobookshelf.**

| | Windows | macOS | Linux |
|---|---|---|---|
| Configuración de Jellywheel, Audiobookshelf y su clave de API | `%APPDATA%\jellywheel` | `~/Library/Application Support/jellywheel` | `~/.config/jellywheel` |
| Registro | `%LOCALAPPDATA%\jellywheel\state` | `~/Library/Application Support/jellywheel/state` | `~/.local/state/jellywheel` |
| Carpeta de música, Jellyfin y clave de API | `%APPDATA%\music-sync` | `~/Library/Application Support/music-sync` | `~/.config/music-sync` |
| Copias de las bases de datos de los iPods | `%LOCALAPPDATA%\music-sync\data` | `~/Library/Application Support/music-sync/data` | `~/.local/share/music-sync` |
| Archivos temporales y videos convertidos | `%LOCALAPPDATA%\jellywheel\cache`, `%LOCALAPPDATA%\music-sync\cache` | `~/Library/Caches/jellywheel`, `~/Library/Caches/music-sync` | `~/.cache/jellywheel`, `~/.cache/music-sync` |

Si usas el music-sync original en el mismo computador, comparte las carpetas `music-sync`.
