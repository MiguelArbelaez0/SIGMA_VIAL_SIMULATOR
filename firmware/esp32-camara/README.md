# Cámara Freenove ESP32-WROVER-DEV

Abre esta carpeta con **PlatformIO → Open Project**. El entorno predeterminado `usb` entrega imágenes JPEG de 640 × 480 en la WROVER con PSRAM. Conserva 320 × 240 si la placa arranca sin PSRAM. El PC solicita cada imagen enviando el byte ASCII J. La cámara responde con la marca SVJ1, el tamaño JPEG en cuatro bytes little-endian y la imagen. Cierra cualquier monitor serie antes de conectar la Central.

El puerto empieza a 460800 baudios. La Central solicita la transferencia rápida con `F`; cuando recibe `SVF1`, envía la petición y lee ese fotograma a 921600. Ambas partes vuelven a 460800 al terminar. El firmware anterior sigue aceptando las peticiones normales y la Central recupera la velocidad base si falla la transferencia rápida.

El entorno alternativo `presentacion` conecta la cámara al punto de acceso del procesador. Usa las macros privadas `SIGMA_AP_SSID` y `SIGMA_AP_PASSWORD` de `../esp32-procesador/include/ap_local.h`. Ejecuta `pio run -e presentacion` para compilar la variante inalámbrica. Para la variante de campus usa `pio run -e freenove_esp32_wrover` con la macro privada `SIGMA_WIFI_PASSWORD` en `include/wifi_local.h`.

Para la integración de cuatro cámaras, cada entorno `presentacion_norte`, `presentacion_sur`, `presentacion_oriente` y `presentacion_occidente` asigna un identificador de acceso. Estas variantes mantienen la transmisión JPEG por USB para que SIGMA VIAL muestre cada video y, en paralelo, se conectan al punto de acceso del procesador para enviarle un fotograma QVGA por TCP al puerto `5051` cada 1,6 segundos, con los accesos escalonados para evitar colisiones. El procesador estima las cuatro colas; el PC no participa en el análisis de imagen. Carga cada entorno en la placa que corresponde al acceso. El PC puede seguir conectado por USB al procesador, sin unirse a la red de las cámaras.

Para instalar, identifica el puerto con `pio device list` antes y después de desconectar solo el USB de la cámara. Con la placa reconectada y el monitor cerrado, usa `pio run -e ENTORNO -t upload --upload-port PUERTO` con el entorno del acceso y el puerto verificado. Los cuatro perfiles por acceso anuncian su IP fija y su URL de video en el monitor a 460800 baudios.

Para la presentación USB, conecta ambas placas al PC. En **Cambiar dirección** introduce el puerto del procesador (`COM3` en el equipo verificado). En **Central de Monitoreo → Norte → Opciones → Editar URL** introduce solo el puerto de la cámara (`COM4`). SIGMA VIAL recuerda ambos valores.

### Cuatro cámaras en Estudiantes-CEIPA

Cada cámara se conecta como cliente, recibe su IP por DHCP y anuncia su nombre por mDNS. Guarda la contraseña en la macro `SIGMA_WIFI_PASSWORD` de `include/wifi_local.h`, un archivo local ignorado por Git.

| Acceso | Entorno PlatformIO | Dirección del video |
| --- | --- | --- |
| Norte | `ceipa_norte` | `http://sigma-cam-norte.local/stream` |
| Sur | `ceipa_sur` | `http://sigma-cam-sur.local/stream` |
| Oriente | `ceipa_oriente` | `http://sigma-cam-oriente.local/stream` |
| Occidente | `ceipa_occidente` | `http://sigma-cam-occidente.local/stream` |

1. Para la primera carga, conecta las cámaras al PC por USB de datos. En esta carpeta ejecuta `pio run -e ceipa_norte` para compilar Norte. Tras identificar esa placa en `pio device list`, añade `-t upload --upload-port PUERTO` al comando. Repite con el entorno y el puerto de cada acceso.
2. El monitor serie a 460800 baudios muestra la IP y la URL tras obtener DHCP. Con las placas configuradas puedes alimentarlas desde el enchufe.
3. Con el PC en **Estudiantes-CEIPA**, selecciona **Ver las 4 cámaras → Ajustes → Usar las cámaras de Estudiantes-CEIPA** una vez. En adelante basta con **Ver las 4 cámaras**. Si el nombre local no resuelve, usa **Opciones → Editar URL** e introduce la URL con la IP anunciada por esa cámara. Para probar el acceso directo desde el navegador, cierra la transmisión del mismo acceso en la Central.
4. Si el monitor anuncia IP pero el PC tampoco recibe video por esa IP, comprueba con el administrador si la red permite conexiones entre clientes. El video se puede ver sin el procesador. Para enviarle además las imágenes por el puerto 5051, el procesador debe usar su entorno de campus `esp32dev` y ser accesible como `sigma-procesador.local`.

### Cámaras alimentadas desde el enchufe

1. Conecta el procesador al PC por USB y alimenta las cámaras. Cada placa con su perfil de acceso se une a la red del procesador.
2. En la pantalla principal de SIGMA VIAL pulsa **Ver las 4 cámaras**. Este botón abre la Central e inicia los cuatro videos. En Windows usa el perfil guardado **SIGMA-VIAL-Prueba-cf98** para las cámaras de presentación. Si antes guardaste otras fuentes, puedes elegir **Ajustes → Usar las cámaras Wi-Fi del procesador**. La primera vez en otro PC, guarda la red desde el menú Wi-Fi de Windows.
3. La Central guarda la dirección de cada acceso y muestra **En vivo** cuando recibe video. Si una cámara arranca tarde o pierde señal, su tarjeta muestra **Sin señal** y vuelve a buscar imágenes automáticamente. **Detener reintentos** cancela la búsqueda de ese acceso. El panel del procesador sigue usando COM3 en este equipo.

| Acceso | Perfil grabado | URL de video |
| --- | --- | --- |
| Norte | `presentacion_norte` | `http://192.168.4.240/stream` |
| Sur | `presentacion_sur` | `http://192.168.4.241/stream` |
| Oriente | `presentacion_oriente` | `http://192.168.4.242/stream` |
| Occidente | `presentacion_occidente` | `http://192.168.4.243/stream` |

Al terminar puedes volver al Wi-Fi habitual de Windows. Para usar el multipuerto, elige **Ajustes → Detectar y conectar las cuatro cámaras USB**.

La asignación de pines corresponde al [ejemplo CameraWebServer de Freenove](https://github.com/Freenove/Freenove_ESP32_WROVER_Board/tree/main/C/Sketches/Sketch_06.1_CameraWebServer).

### Medición opcional en Norte por USB

La central envía `C` seguido de ocho coordenadas uint16 little-endian (x e y de los dos extremos de cada carril, en el espacio de referencia 320 × 240) para guardar la referencia vacía en RAM. La cámara las proyecta a la resolución de captura. Después solicita cada observación con `N`. Ambos comandos devuelven `SVJ2`, la longitud JPEG uint32 little-endian, un byte de conteo y el JPEG del mismo fotograma. El valor 255 indica una lectura no disponible. `J` conserva el formato de video `SVJ1`.

La placa decodifica el JPEG, compara el color a lo largo de las guías con el fondo y cuenta tramos contrastados cuyos extremos permanecen estables al menos 0,7 segundos. La muestra describe la fila visible en ese instante. Sigue los pasos de [calibración y presentación](../../README.md#medir-la-fila-de-norte-con-la-cámara).
