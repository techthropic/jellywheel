# Jellywheel

[English](README.md) · **Español**

**Pon tu música en un iPod viejo sin iTunes, y mantenla al día.** Marca tus listas de Jellyfin, o artistas y álbumes de una
carpeta. Después de la primera vez, basta con conectar el iPod. También puede llevar tus podcasts y audiolibros.

Para quien tiene un iPod de rueda guardado en un cajón. En Linux, Windows y Mac.

<img src="data/screenshots/demo-es.gif" width="520" alt="Demo: se marcan tres listas de Jellyfin en Jellywheel, se oprime Sincronizar ahora y el iPod queda con 28 canciones">

> **Estado: temprano.** Una persona lo usa en Linux con dos iPod Video. La versión de Windows es nueva.
> La de macOS es una **beta**: pasa las pruebas automáticas en un Mac, pero nadie ha sincronizado un iPod real con ella.
> Los podcasts son nuevos: se probaron en un iPod real. Los audiolibros todavía no se han probado en ninguno.
> [Qué dispositivos se han probado](#dispositivos) · [Qué borra una sincronización](#antes-de-sincronizar-qué-borra)

## Cómo funciona

<img src="data/diagrams/flow-es.png" width="820" alt="Jellyfin dice qué canciones, tu carpeta de música tiene los archivos y Jellywheel los copia al iPod">

**Con [Jellyfin](https://jellyfin.org), la forma recomendada.** Arma tus listas en Jellyfin, márcalas en Jellywheel y pasan
al iPod, junto con tus favoritos. Si cambias una lista, el iPod se pone al día la próxima vez que lo conectes. Jellyfin dice
*qué* canciones; los archivos se leen de tu carpeta de música, así que esa carpeta tiene que estar abierta en el mismo
computador (en su disco o como unidad de red).

**Sin servidor.** Marca artistas, álbumes y listas `.m3u` o `.m3u8` directamente de una carpeta de tu computador. No
necesitas ninguna cuenta.

Escribe la base de datos de música de Apple, así que las canciones aparecen en los menús normales del iPod, y también sirve
con iPods que usan [otro firmware](#firmware). Además copia a reproductores que funcionan como memoria USB.

**También podcasts y audiolibros, si quieres.** Salen de [Audiobookshelf](https://www.audiobookshelf.org), un servidor
gratuito que tienes en casa, guarda tus podcasts y audiolibros y recuerda lo que ya oíste: al reproductor van los episodios
más recientes sin terminar, y lo que terminas sale solo. Sin él, salen de una carpeta de tu computador y los manejas a
mano. Con ProkBox5g o Rockbox, [enciende antes su registro de reproducción](docs/guide.es.md#para-que-cuente-lo-que-oyes-en-prokbox5g-o-rockbox).
[Cómo funciona y qué se ha probado](docs/guide.es.md#podcasts-y-audiolibros).

<img src="data/diagrams/episode-es.png" width="820" alt="Al iPod van los episodios más nuevos sin terminar; los que terminas salen, quedan como terminados en Audiobookshelf y el siguiente toma su lugar">

**Pensado para GNOME.** Está hecho con GTK 4 y libadwaita, y en Linux con GNOME nació y se usa a diario. En Windows y
macOS la ventana es la misma.

## ¿Es lo que buscas?

- **Sí**, si quieres poner música en un iPod Video, classic, nano o mini sin iTunes, desde Linux, Windows o Mac; pasar
  listas de Jellyfin a un iPod; o llenar un iPod que usa Rockbox o ProkBox5g.
- **No**, si tienes un iPod touch o un iPhone, o tu música está en Apple Music o Spotify, que solo suena en sus apps.
- **Quizá te sirva más otra cosa:** [iOpenPod](https://github.com/therealsavi/iOpenPod) administra a mano todo el iPod, y
  busca y descarga podcasts por su cuenta, cosa que Jellywheel no hace.
  [Subpod](https://codeberg.org/rfranco/subpod) sincroniza iPods desde Jellyfin y otros servidores como un servicio
  de fondo que se configura en una terminal. Jellywheel es para elegir en una ventana y después solo conectar.

## Instalar

La descarga está en la [página de versiones](https://github.com/techthropic/jellywheel/releases/latest).

| Sistema | Descarga |
|---|---|
| Windows | `Jellywheel-Setup-<version>.exe` |
| macOS (beta) | `Jellywheel-<version>-arm64.dmg`: Apple Silicon (M1 o posterior), macOS 15 o más nuevo |
| Linux | sin descarga: [se instala desde el código](#linux) |

Las versiones de Windows y macOS **no están firmadas**, porque firmarlas se paga cada año. El sistema te va a avisar
que no sabe quién las hizo. El aviso quiere decir justo eso; no quiere decir que haya encontrado algo malo.
Si quieres estar seguro de que el archivo es el que se publicó aquí, [compruébalo](docs/guide.es.md#comprobar-la-descarga) antes
de abrirlo.

### Windows

1. Abre `Jellywheel-Setup-<version>.exe`.
2. Si sale una ventana azul que dice «Windows protegió su PC», haz clic en **Más información** («More info») y luego en
   **Ejecutar de todas formas** («Run anyway»).
3. Abre **Jellywheel** desde el menú Inicio.

### macOS

**Es una beta.** Se construyó y se probó en un Mac en la nube: abre, convierte música y sincroniza con iPods simulados.
**Nadie la ha probado todavía con un iPod real ni en su propio Mac.** Si lo haces,
[cuéntanos cómo te fue](https://github.com/techthropic/jellywheel/issues/new/choose).

Necesitas Apple Silicon (M1 o posterior) y macOS 15 o más nuevo. No hay versión para los Mac Intel: las bibliotecas que
necesita ya no se hacen para ellos.

1. Abre el `.dmg` y arrastra **Jellywheel** a **Aplicaciones**.
2. Ábrelo. macOS dice que no lo puede verificar: cierra ese mensaje sin mover la app a la Papelera.
3. Ve a **Configuración del Sistema → Privacidad y seguridad** («System Settings → Privacy & Security»), baja hasta el
   mensaje sobre Jellywheel y haz clic en **Abrir de todos modos** («Open Anyway»). macOS te pide confirmar, y puede
   pedirte la contraseña. Es posible que lo pida otra vez al actualizar.

Si macOS pregunta si Jellywheel puede usar archivos de un disco extraíble o de red, acepta: el iPod es uno.

### Linux

Necesitas Ubuntu 24.04, Debian 13, Fedora 40, o una versión más nueva, o Arch.

```bash
git clone https://github.com/techthropic/jellywheel.git ~/.local/share/jellywheel/app
cd ~/.local/share/jellywheel/app
./install.sh
```

Córrelo desde tu sesión de escritorio y sin `sudo`. Si falta algo, dice qué paquetes son y te da el comando para
instalarlos. Los detalles están en [Jellywheel en Linux](docs/linux.es.md).

### Actualizar

Cierra antes la ventana de Jellywheel. Se conservan tu configuración, tus reproductores y lo que elegiste.

- **Windows:** corre el instalador nuevo encima de la versión anterior.
- **macOS:** sal desde el ícono de la barra de menús, arrastra la app nueva a **Aplicaciones** y elige **Reemplazar**.
- **Linux:** `cd ~/.local/share/jellywheel/app && git pull && ./install.sh`

## Primeros pasos

En Windows y macOS, Jellywheel puede abrir en inglés. Para cambiarlo: menú de la ventana → **Preferences** → **Interface
Language** → **Español** → **Save**. Guardar pide haber elegido antes la carpeta de la música.

### 1. Di dónde está tu música

<img src="data/screenshots/1-source-es.png" width="400" alt="La primera pantalla, con dos botones: Carpetas de este computador y Listas de Jellyfin"> <img src="data/screenshots/2-jellyfin-es.png" width="400" alt="Preferencias: la dirección, el usuario y la clave de API de Jellyfin, la prueba de conexión y la carpeta de la música">

- **Listas de Jellyfin…**: escribe la dirección de tu servidor, tu usuario y una clave de API (en Jellyfin: Panel de control →
  Claves de API), y oprime **Probar**. Luego elige la carpeta de la música: **la misma que lee Jellyfin**, abierta desde este
  computador, y oprime **Guardar**. Si está en otro equipo, conéctala antes como unidad de red.
- **Carpetas de este computador…**: elige tu carpeta de música. Conviene que tenga una carpeta por artista y, adentro, una
  por álbum. No hay nada más que configurar.

### 2. Agrega tu iPod

Conéctalo y oprime **Agregar reproductor…** Elige su disco, un nombre y el tipo. Esto solo escribe en él un archivo pequeño
de configuración.

<img src="data/screenshots/3-add-es.png" width="460" alt="Agregar reproductor: el disco del iPod, su nombre y su tipo">

### 3. Marca lo que quieres llevar

Listas de Jellyfin, o artistas y álbumes de tu carpeta. Muestra cuánto ocupa cada cosa y si todo cabe.

<img src="data/screenshots/4-choose-jellyfin-es.png" width="400" alt="Las listas de Jellyfin con su casilla, y el espacio que ocupan o liberan"> <img src="data/screenshots/4-choose-folders-es.png" width="400" alt="Artistas y álbumes de una carpeta, con el total abajo">

**Podcasts y audiolibros**, si los quieres: escribe la dirección de Audiobookshelf y una clave de API en **Preferencias**, o
elige ahí una carpeta, y oprime **Guardar**. Luego enciende **Copiar podcasts y audiolibros** en la página del reproductor
y marca los tuyos. El reproductor también necesita tener música elegida.
[Paso a paso](docs/guide.es.md#podcasts-y-audiolibros).

<img src="data/screenshots/7-podcasts-es.png" width="400" alt="Podcasts y audiolibros de Audiobookshelf, con una casilla cada uno y cuántos episodios de cada podcast dejar en el reproductor">

### 4. Mira antes de sincronizar

**Ver qué cambiaría** lista lo que se copiaría y lo que se quitaría, sin tocar nada. En Windows y macOS aparece sola la
primera vez, y no se toca la música hasta que la aceptes.

<img src="data/screenshots/5-preview-es.png" width="560" alt="La vista previa: cuántas canciones se escribirían, renombrarían y quitarían, una por una">

### 5. Oprime Sincronizar ahora

Espera la notificación que dice que ya lo puedes desconectar. **Detener** es seguro: lo copiado se queda y lo demás pasa la
próxima vez.

<img src="data/screenshots/6-syncing-es.png" width="400" alt="Una sincronización en curso, con su porcentaje y el botón Detener">

### Desde ahí, solo conéctalo

<img src="data/diagrams/plug-es.png" width="820" alt="Cada vez que lo conectas: Jellywheel lo reconoce, compara, copia y lo expulsa">

El ícono de la bandeja (la barra de menús en un Mac) lo hace solo. Se puede apagar en cada reproductor con **Sincronizar al
conectar**. En Windows y macOS, el ícono solo arranca con tu sesión si **Arrancar al iniciar sesión** está encendido en
Preferencias.

Si el iPod no aparece, mira [problemas y soluciones](docs/guide.es.md#problemas-y-soluciones).

## Antes de sincronizar: qué borra

<img src="data/diagrams/keep-es.png" width="820" alt="Una sincronización agrega lo que marcaste, quita lo que copió Jellywheel y desmarcaste, y no toca lo que pusieron otros programas">

**Sincronizar quita del reproductor las canciones que copió Jellywheel y que ya no tienes elegidas.** Si desmarcas un
artista o una lista, sus canciones salen en la siguiente sincronización. Pasa lo mismo si borras las canciones de tu
carpeta de música o las sacas de la lista. La música de tu computador nunca se cambia.

- **En Windows y macOS**, la primera sincronización de cada reproductor muestra una vista previa que tienes que aceptar.
  Nunca empieza sola. Cuando una termina bien, las siguientes corren sin preguntar. En Linux no existe ese paso: usa **Ver
  qué cambiaría** si quieres mirar antes.
- **La música que puso iTunes u otro programa en el iPod se queda**, y ocupa espacio. Si además la eliges en Jellywheel,
  quedará dos veces.
- **Los archivos de la carpeta oculta `iPod_Control/Music` del iPod que no estén en su base de datos se borran**, porque
  se toman por restos de una sincronización interrumpida. No guardes ahí archivos tuyos. Si la base
  falta o está vacía (un iPod dañado), se niega a sincronizar, para que primero puedas rescatar la música.
- **Los podcasts y audiolibros** que copió Jellywheel salen cuando los desmarcas y, con Audiobookshelf, cuando los terminas
  o cuando episodios más nuevos toman su lugar. [Los detalles](docs/guide.es.md#cuándo-sale-algo).
- **No sincronices el mismo iPod también con iTunes o el Finder.** Pueden ofrecerte borrarlo y empezar de cero.
- Antes de cada sincronización de un iPod se guarda en tu computador una copia de su base de datos. Es la lista de las
  canciones, no las canciones: conserva los originales.

Se detiene sin cambiar nada si no hay nada elegido, la música no cabe, la carpeta de la música no está, o desapareció una
lista o una carpeta elegida.

## Dispositivos

**Esta lista crece contigo.** Dos iPods y una persona no alcanzan para veinte años de modelos. Si tienes uno de los 🟡,
puedes ser la primera persona en confirmarlo: **[cuéntanos cómo te fue](https://github.com/techthropic/jellywheel/issues/new?template=it-worked.yml)**. Toma un minuto, y si quieres tu nombre
queda en la última columna.

✅ sincronizado con uno real · 🟡 debería funcionar y nadie lo ha confirmado todavía · ❓ dudoso · ❌ no funciona

| Dispositivo | Linux | Windows | macOS | Confirmado por |
|---|:---:|:---:|:---:|---|
| **iPod Video**, 5.ª generación (2005) | ✅ | 🟡 | 🟡 | Techthropic |
| **iPod Video**, generación 5.5 (fines de 2006) | ✅ | ✅ | 🟡 | Techthropic |
| **iPod classic**, 6.ª generación (2007), 80 y 160 GB | 🟡 | 🟡 | 🟡 | *¿tú?* |
| **iPod classic**, generación 6.5 (2008), 120 GB | 🟡 | 🟡 | 🟡 | *¿tú?* |
| **iPod classic**, 7.ª generación (2009), 160 GB | 🟡 | 🟡 | 🟡 | *¿tú?* |
| **iPod nano**, 1.ª y 2.ª generación (2005, 2006) | 🟡 | 🟡 | 🟡 | *¿tú?* |
| **iPod nano**, 3.ª y 4.ª generación (2007, 2008) | 🟡 | 🟡 | 🟡 | *¿tú?* |
| **iPod mini**, 1.ª y 2.ª generación (2004, 2005) | 🟡 | 🟡 | 🟡 | *¿tú?* |
| **iPod**, 3.ª y 4.ª generación, y **iPod photo** (2003 a 2005) | 🟡 | 🟡 | 🟡 | *¿tú?* |
| **iPod**, 1.ª y 2.ª generación (2001, 2002): necesitan un puerto FireWire | ❓ | ❓ | ❓ | *¿tú?* |
| **iPod nano**, 5.ª generación en adelante (desde 2009) | ❓ | ❌ | ❌ | |
| **iPod shuffle**, todos | ❓ | ❌ | ❌ | |
| **iPod touch, iPhone** | ❌ | ❌ | ❌ | |
| **Reproductores que funcionan como memoria USB** | 🟡 | 🟡 | 🟡 | *¿tú?* |

- **iPod classic, nano de 3.ª y 4.ª generación:** su base de datos de música tiene que ir firmada. El código lo hace, pero
  no lo hemos probado con uno real. El autor de pygpod, de donde viene parte de nuestro código, reporta que un classic de 6.ª y
  otro de 7.ª le funcionaron en Linux. También pueden pedir [su número de modelo](docs/guide.es.md#pide-el-número-de-modelo-del-ipod).
- Donde dice ❌ en Windows y macOS para el nano y el shuffle, Jellywheel los rechaza y no les cambia nada.

### Firmware

| Firmware | Probado en | |
|---|---|---|
| **El original de Apple**, 1.3 | iPod Video 5G y 5.5G | ✅ |
| **[ProkBox5g](https://github.com/prokbox/prokbox5g)**, 0.9.0 | iPod Video 5G y 5.5G | ✅ El que usamos a diario: una versión libre de Rockbox hecha para estos dos iPods, con menús al estilo del original. También reproduce los videoclips |
| **[Rockbox](https://www.rockbox.org)**, 4.0 | iPod Video 5G | ✅ |

La misma sincronización sirve para el firmware de Apple y para el otro: un iPod que tenga los dos ve la misma música en ambos.

### Sistemas

| Sistema | Qué se probó |
|---|---|
| **Linux** | ✅ Con iPods reales, en uso diario en Ubuntu 24.04 con GNOME. Otros escritorios: sin probar |
| **Windows 11** | 🧪 En una máquina virtual, con un iPod Video real (5.5G) que ya tenía música y videos: se agregaron canciones y no cambió nada más. Jellyfin en Windows: sin probar |
| **macOS** | 🧪 Beta. En un Mac en la nube (Apple Silicon, macOS 15.5): abre, y las pruebas automáticas pasan con iPods simulados, en FAT32 y HFS+. **Nunca con un iPod real**, así que la columna de macOS de arriba es lo que esperamos |

- **Los iPods formateados en un Mac (HFS+)** solo funcionan con la versión de macOS, y eso es beta: nunca se ha probado con
  uno real. En Windows y Linux, el iPod tiene que estar en formato de Windows (FAT32). Cambiar el formato lo borra.
- **Los videoclips** son opcionales y necesitan Jellyfin; no se pueden elegir de carpetas. Ver
  [la guía](docs/guide.es.md#videoclips).
- **Los podcasts** se probaron en un iPod Video real, en Linux. **Los audiolibros** solo pasan las pruebas automáticas con iPods
  simulados: nadie los ha probado en uno real.

**¿Lo probaste? [Funcionó](https://github.com/techthropic/jellywheel/issues/new?template=it-worked.yml) · [No funcionó, u otra cosa](https://github.com/techthropic/jellywheel/issues/new/choose)**. Los dos sirven igual: una falla con sus detalles
es lo que pone a andar el siguiente iPod.

## Desinstalar

Primero, con cada reproductor conectado, oprime **Dejar de administrar…** en la ventana. Le devuelve la configuración que
tenía y no borra música.

- **Windows:** sal desde el ícono de la bandeja y luego ve a Configuración → Aplicaciones → Aplicaciones instaladas →
  **Jellywheel** → Desinstalar.
- **macOS:** apaga **Arrancar al iniciar sesión** en Preferencias, sal desde el ícono de la barra de menús y mueve
  Jellywheel a la Papelera.
- **Linux:** corre `./install.sh uninstall` desde su carpeta.

**La música se queda en el reproductor.** En el computador se queda tu configuración, **incluidas las claves de API de
Jellyfin y Audiobookshelf**, junto con el registro y las copias de las bases de datos de los iPods.
[Dónde está cada cosa](docs/guide.es.md#dónde-se-guarda-cada-cosa), si quieres borrarla a mano. También puedes revocar cada
clave en su servidor.

## Más

- [Guía](docs/guide.es.md): cómo se elige, podcasts y audiolibros, videos, espacio, expulsar, problemas y dónde
  se guarda cada cosa.
- [Jellywheel en Linux](docs/linux.es.md): paquetes, el servicio, actualizar.
- [Cómo aportar](CONTRIBUTING.md) y [cambios por versión](CHANGELOG.md), en inglés. ¿Usas un asistente de IA? Muéstrale
  [AGENTS.md](AGENTS.md).

Es un proyecto personal: los reportes se leen, pero sin plazos prometidos.

## Quién lo hace

**Un iPod de 2005 no te pide cuenta, suscripción ni permiso para tocar tu música.**

¿En qué momento lo que compramos dejó de ser nuestro? Es una de las preguntas de **Techthropic**, un canal documental sobre
cómo la tecnología transforma la cultura, el poder, la economía y la vida diaria. Los primeros documentales están en camino:
**[suscríbete en YouTube para ver el primero](https://www.youtube.com/@Techthropic)**.

También en [Instagram](https://www.instagram.com/techthropic) · [TikTok](https://www.tiktok.com/@techthropic) ·
[X](https://x.com/techthropic)

## Créditos y licencia

Jellywheel se apoya en el trabajo de otros:

- **[music-sync](https://github.com/harry42203/music-sync)**, de Ballycon (GPL-3.0-or-later), hace la sincronización. **Por
  ahora, Jellywheel trae su propia copia con parches** de la versión 0.5.9: agregan Windows y macOS, la elección por carpetas
  y la protección de la música que no es nuestra ([todos los cambios](vendor/music-sync/CHANGES.md)). Se los vamos a proponer
  a su autor. Si los adopta, Jellywheel podrá usar el original directamente, sin una copia propia. Mientras tanto, los
  problemas de esta copia son nuestros: por favor no se los reportes a su autor.
- **[pygpod](https://github.com/Bionded/pygpod)**, de Yurii Kovrihin (LGPL-2.1-or-later), se usa para escribir la base de
  datos del iPod en Windows y macOS. Se incluye una parte de la versión 0.2.3; [cuál](vendor/pygpod/README.md). Desciende de
  libgpod, que es lo que Jellywheel usa en Linux.

- **[ProkBox5g](https://github.com/prokbox/prokbox5g)**, el firmware que usamos en nuestros iPods: los videoclips se convierten siguiendo la receta de su convertidor.
- Las versiones de Windows y macOS llevan [GTK](https://www.gtk.org), libadwaita, [Python](https://www.python.org),
  [FFmpeg](https://ffmpeg.org) (compilado con GPL), [pystray](https://github.com/moses-palmer/pystray) (LGPL-3.0) y otro
  software libre. La carpeta `licenses` que va dentro del programa los nombra uno por uno, con su licencia y dónde está su
  código.

Jellywheel es software libre con licencia [GPL-3.0-or-later](LICENSE), incluidos sus íconos y dibujos. Se hizo con Claude
(Anthropic) como asistente de programación.

Jellywheel no lo hacen, respaldan ni atienden el proyecto Jellyfin ni Apple. iPod, iTunes y Mac son marcas de Apple Inc.
