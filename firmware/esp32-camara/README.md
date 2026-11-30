# Cámara Freenove ESP32-WROVER-DEV

Abre esta carpeta con **PlatformIO → Open Project**. El entorno predeterminado `usb` entrega imágenes JPEG de 640 × 480 en la WROVER con PSRAM. Conserva 320 × 240 si la placa arranca sin PSRAM. El PC solicita cada imagen enviando el byte ASCII J. La cámara responde con la marca SVJ1, el tamaño JPEG en cuatro bytes little-endian y la imagen. Cierra cualquier monitor serie antes de conectar la Central.

El puerto empieza a 460800 baudios. La Central solicita la transferencia rápida con `F`; cuando recibe `SVF1`, envía la petición y lee ese fotograma a 921600. Ambas partes vuelven a 460800 al terminar. El firmware anterior sigue aceptando las peticiones normales y la Central recupera la velocidad base si falla la transferencia rápida.

El entorno alternativo `presentacion` conecta la cámara al punto de acceso del procesador. Usa las macros privadas `SIGMA_AP_SSID` y `SIGMA_AP_PASSWORD` de `../esp32-procesador/include/ap_local.h`. Ejecuta `pio run -e presentacion` para compilar la variante inalámbrica. Para la variante de campus usa `pio run -e freenove_esp32_wrover` con la macro privada `SIGMA_WIFI_PASSWORD` en `include/wifi_local.h`.

Para la integración de cuatro cámaras, cada entorno `presentacion_norte`, `presentacion_sur`, `presentacion_oriente` y `presentacion_occidente` asigna un identificador de acceso. Estas variantes mantienen la transmisión JPEG por USB para que SIGMA VIAL muestre cada video y, en paralelo, se conectan al punto de acceso del procesador para enviarle un fotograma QVGA por TCP al puerto `5051` cada 1,6 segundos, con los accesos escalonados para evitar colisiones. El procesador estima las cuatro colas; el PC no participa en el análisis de imagen. Carga cada entorno en la placa que corresponde al acceso. El PC puede seguir conectado por USB al procesador, sin unirse a la red de las cámaras.

Para instalar, identifica el puerto con `pio device list` antes y después de desconectar solo el USB de la cámara. Con la placa reconectada y el monitor cerrado, usa `pio run -t upload --upload-port PUERTO` sustituyendo PUERTO por el puerto verificado. En las variantes inalámbricas el monitor a 115200 baudios anuncia la IP asignada por DHCP y la URL del video.

Para la presentación USB, conecta ambas placas al PC. En **Cambiar dirección** introduce el puerto del procesador (`COM3` en el equipo verificado). En **Central de Monitoreo → Norte → Opciones → Editar URL** introduce solo el puerto de la cámara (`COM4`). SIGMA VIAL recuerda ambos valores.

En el flujo de cuatro cámaras, alimenta el procesador y conecta sus USB al PC. Conecta las cuatro cámaras por USB al mismo PC/hub y configura sus cuatro puertos en **Central de Monitoreo → Detectar y conectar las cuatro cámaras USB**. El procesador crea la red privada **SIGMA-VIAL-Prueba-cf98** y las cámaras se conectan a ella como clientes. El PC no tiene que cambiar de red: SIGMA VIAL muestra cada cámara por USB y conversa con el procesador por su puerto USB. Así el punto de acceso queda disponible para las cuatro cámaras.

La asignación de pines corresponde al [ejemplo CameraWebServer de Freenove](https://github.com/Freenove/Freenove_ESP32_WROVER_Board/tree/main/C/Sketches/Sketch_06.1_CameraWebServer).

### Medición opcional en Norte por USB

La central envía `C` seguido de ocho coordenadas uint16 little-endian (x e y de los dos extremos de cada carril, en el espacio de referencia 320 × 240) para guardar la referencia vacía en RAM. La cámara las proyecta a la resolución de captura. Después solicita cada observación con `N`. Ambos comandos devuelven `SVJ2`, la longitud JPEG uint32 little-endian, un byte de conteo y el JPEG del mismo fotograma. El valor 255 indica una lectura no disponible. `J` conserva el formato de video `SVJ1`.

La placa decodifica el JPEG, compara el color a lo largo de las guías con el fondo y cuenta tramos contrastados cuyos extremos permanecen estables al menos 0,7 segundos. La muestra describe la fila visible en ese instante. Sigue los pasos de [calibración y presentación](../../README.md#medir-la-fila-de-norte-con-la-cámara).
