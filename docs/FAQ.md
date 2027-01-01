# Preguntas Frecuentes y Guía de Herramientas (FAQ) - Oráculo de Nueva Eternia

> Guía de referencia rápida y resolución de dudas sobre todas las funciones y herramientas activas en la versión actual de la app.

---

## Índice Rápido
1. [Mi Fortaleza & Gestión de Colección](#1-mi-fortaleza--gestión-de-colección)
2. [Nueva Eternia & Catálogo Maestro](#2-nueva-eternia--catálogo-maestro)
3. [Alertas Push de Telegram & El Ojo de Sauron](#3-alertas-push-de-telegram--el-ojo-de-sauron)
4. [Centinela Autónomo & Caza en Vinted](#4-centinela-autónomo--caza-en-vinted)
5. [El Purgatorio & Vinculación de Ofertas](#5-el-purgatorio--vinculación-de-ofertas)
6. [Seguridad, Dispositivos & Ajustes](#6-seguridad-dispositivos--ajustes)

---

## 1. Mi Fortaleza & Gestión de Colección

### ¿Cómo aseguro una figura en mi colección o lista de deseos?
* **Asegurar en la Fortaleza:** Pulsa el botón con icono de verificación `✓ En Sanctum` o el lateral de la tarjeta en el Catálogo para confirmar que ya posees la figura física.
* **Lista de Deseos:** Pulsa el icono de la estrella `☆ Deseo` para seguir una figura en tu radar de compras pendientes.
* **Liberar o Desvincular:** Si vendes o retiras una figura, al pasar el cursor o pulsar sobre el botón de posesión cambiará a `Liberar`, removiéndola inmediatamente de tu búnker.

### ¿Qué es el Modo Incógnito y cómo se activa?
* **Control Único de Visibilidad:** El icono del ojo `👁️` en la barra superior (o `Ctrl+I` / doble `Esc`) gobierna de forma unificada todos los importes de la aplicación. Con el ojo abierto, todos los valores (precios de mercado, costes manuales, ROI y casillas editables dentro de cada figura) se muestran nítidos; al cerrarlo, todo queda difuminado de inmediato.
* **Cobertura Total:** Se aplica de extremo a extremo:
  - **Dashboard:** Difumina el Índice de Mercado (EMI), Plusvalía Neta, Gangas/Ahorro, desgloses por Waves, PVP de salida, Coste y retorno (ROI).
  - **Catálogo & Fortaleza:** Difumina precios de ofertas, mínimos históricos, ROI, costes de adquisición y precios puestos en casa (`Landed Price`).
  - **Blindaje de Precios Manuales:** Con el Modo Incógnito activo, las casillas manuales de "Inversión (Tu Precio)" y "Precio de Lanzamiento" en las fichas y editores se difuminan, bloquean su edición/enfoque (`readOnly`, `tabIndex=-1`) y desactivan tooltips reveladores, impidiendo ver el valor real al posar el cursor o tabular.
* **Protección:** Ideal para capturas de pantalla, grabaciones o para mostrar tu colección a terceros sin revelar tu inversión monetaria.

### ¿Cómo funcionan los Cromos TCG Digitales y las Tarjetas Foil?
* **Apertura Bajo Demanda:** Pulsa el botón del cromo dentro de la ficha de cualquier figura para desplegar el modal interactivo de la carta coleccionable estilo *Magic: The Gathering / Secret Lair*.
* **Carga Perezosa (Lazy Loading):** El generador de cromos se descarga exclusivamente al solicitarlo (ahorrando 94 kB en la carga inicial de la aplicación).
* **Efecto Holográfico a 60 FPS:** Las tarjetas cuentan con inclinación 3D y reflejos foil acelerados por variables CSS directas en el navegador, garantizando máxima fluidez sin caídas de frames.

### ¿Cómo puedo exportar mi inventario?
* **Excel No Adquiridos (Origins):** Pulsa `Excel No Adquiridos` a la izquierda de `Excel Origins` en **Orbe de Grayskull** para descargar únicamente los artículos de la línea **Origins** que aún no tienes en tu poder en una sola pestaña, incluyendo `Name`, `Wave`, `Year` y `Detail Link` ordenados por `Name`, `Year` y `Retail`.
* **Exportación a Excel:** Pulsa `Excel Origins` o `Excel Vintage` en el panel principal de **Orbe de Grayskull** (con casilla opcional para incluir columnas personales de precio, fecha de compra, estado, grading y notas).
* **Bóveda SQLite:** Desde **Configuración > Héroes**, pulsa el icono de base de datos junto al héroe deseado para generar un volcado portátil en base de datos relacional estándar de su inventario.

---

## 2. Nueva Eternia & Catálogo Maestro

### ¿Cómo busco figuras por su identificador numérico (ID)?
* **Búsqueda por ID:** Escribe el número en el buscador superior (por ejemplo `12033` o `#12033`). El catálogo filtrará al instante a 0ms la figura correspondiente.
* **Búsqueda por Nombre o Sub-categoría:** Puedes combinar búsquedas por nombre de personaje (ej. `He-Man`, `Skeletor`) o por línea (`Origins`, `Turtles of Grayskull`).

### ¿Cómo funciona la ordenación simétrica de la barra de controles?
* **Botón NOM:** Ordena el catálogo alfabéticamente por el nombre canónico de la figura.
* **Botón ID:** Ordena las piezas cronológica y numéricamente por su identificador único de base de datos.
* **Botón OFERTAS:** Prioriza las figuras que cuentan con oportunidades activas o coincidencias en el Purgatorio.
* **Botón SET:** Ordena según el porcentaje de completitud de la sub-categoría a la que pertenece la pieza.
* **Alternar Sentido:** Pulsa la flecha `↑` o `↓` para conmutar entre orden ascendente y descendente.

### ¿Cómo funcionan las Fotos Trimestrales de precios y la Guía de Compra?
* **Gráfico Individual por Figura:** Al abrir la ficha de cualquier figura en Nueva Eternia, Vintage, Subastas o Mi Fortaleza verás su evolución de **Precio Medio Ponderado** construida mediante fotos trimestrales (`YYYY-T1`..`T4`) más el pulso reciente.
* **Memoria Histórica Persistente:** Si una figura escasa deja de tener ofertas activas, el sistema conserva su precio medio ponderado histórico, su apreciación respecto al PVP original y su **Guía de Compra (P25)** para evaluar futuras reapariciones.
* **Índice Global y por Categoría (EMI):** En **Orbe de Grayskull**, puedes pulsar sobre **"Global (Catálogo)"** o sobre cualquiera de las subcategorías para aislar la curva de evolución correspondiente.

---

## 3. Alertas Push de Telegram & El Ojo de Sauron

### ¿Cómo configuro para recibir SOLO alertas de figuras que NO tengo?
* **Desde la App Web:** Ve a **Configuración** (`Ajustes`), localiza la tarjeta **Alertas Push de Telegram** y activa el interruptor `Solo Figuras NO Poseídas`.
* **Desde el móvil por Telegram:** Envía el comando `/alertas` a tu bot de Telegram y pulsa el botón interactivo inline para alternar el filtro.
* **Resultado:** Se silenciarán automáticamente todas las alertas de compras obligatorias y chollos para piezas que ya consten como aseguradas en tu Fortaleza.

### ¿Qué tipos de alertas automáticas envía el bot?
* **🚨 Compras Obligatorias:** Oportunidades excepcionales con Opportunity Score de 90+ puntos y alto descuento respecto a mercado.
* **⭐ Lista de Deseos:** Notificación instantánea cuando se detecta a la venta una figura que tienes marcada en deseos.
* **🎯 Precio Objetivo:** Alerta personalizada si el precio de una figura cae por debajo del umbral que fijaste en El Centinela.
* **🔥 Gangas de Vinted:** Notificaciones de incursiones del cazador autónomo cuando el coste total (Landed Price) es inferior al precio de referencia.

---

## 4. Centinela Autónomo & Caza en Vinted

### ¿Qué es el Centinela de Vinted y cómo trabaja?
* **Incursiones 24/7:** Ejecuta batidas automáticas a intervalos aleatorios de 100 a 120 minutos para eludir bloqueos.
* **IP Rotatoria:** Opera a través de proxys y entornos protegidos para consultar el mercado de segunda mano en tiempo real.
* **Landed Price Real:** Calcula el coste final sumando precio de producto + gastos de envío (5,00€) + tasa de seguro de comprador (2%).

### ¿Cómo lanzo una incursión de caza manual?
* **Caza Canónica:** Envía `/caza` por Telegram para rastrear las 4 familias principales de Masters of the Universe.
* **Caza Específica:** Envía `/caza [nombre]` (ej. `/caza trap jaw origins`) para buscar una figura puntual.
* **Pausar o Reanudar:** Usa `/centinela on` o `/centinela off` para controlar el piloto automático.

---

## 5. El Purgatorio & Vinculación de Ofertas

### ¿Qué es el Purgatorio y por qué van ofertas allí?
* **Cámara de Validación:** Las ofertas extraídas por scrapers que no alcanzan un 90% de coincidencia automática se depositan en el Purgatorio para revisión humana.
* **Protección Vintage Estricta:** Ninguna figura o lote de los años 80 se vincula automáticamente al catálogo; todas pasan obligatoriamente por el Purgatorio para garantizar rigor histórico.
* **Emparejamiento Rápido:** Puedes pulsar `Vincular` para asociar la oferta a la figura correcta del catálogo o `Bloquear` para enviarla a la lista negra permanente.

---

## 6. Seguridad, Dispositivos & Ajustes

### ¿Cómo autorizo un nuevo dispositivo o navegador?
* **Alerta Soberana:** Al iniciar sesión desde un nuevo navegador, el sistema enviará un mensaje con botones `[ ✅ Permitir ]` y `[ 🚫 Bloquear ]` a tu Telegram.
* **Gestión de Dispositivos:** Puedes auditar y revocar huellas dactilares autorizadas en la pestaña **Dispositivos** de Configuración o con `/devices` en Telegram.

### ¿Cómo se gestionan los certificados SSL (HTTPS)?
* **Guardián Automatizado:** El servidor comprueba diariamente la caducidad del certificado Let's Encrypt para `oraculo-eternia.duckdns.org`.
* **Renovación Anticipada:** Si faltan 14 días o menos para expirar, GitHub Actions o el backend ejecutan la renovación remota por SSH.
* **Diagnóstico Remoto:** Puedes escribir `/ssl` en Telegram para conocer los días restantes de validez o `/renew_ssl` para forzar la renovación inmediata.
