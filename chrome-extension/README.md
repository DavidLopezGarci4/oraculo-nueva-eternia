# Extensión Chrome: Oráculo de Nueva Eternia - Scanner Multitienda (v1.1)

Captura pasiva desde tu navegador real para alimentar el **Purgatorio** y actualizar el **histórico de precios y volatilidad** en tu colección sin tráfico automatizado ni bloqueos anti-bot.

## Tiendas Soportadas

- **Wallapop** (`wallapop.com`)
- **Vinted** (`vinted.es`, `vinted.fr`, `vinted.com`)
- **eBay.es** (`ebay.es`, `ebay.com`) — listados `/sch/`, `/b/`, `/str/` y fichas `/itm/`
- **SmythsToys** (`smythstoys.com`) — búsquedas `/search`, categorías y fichas `/p/`
- **Fantasía Personajes** (`fantasiapersonajes.es`) — búsquedas y fichas de producto

## Instalación o Recarga tras Actualizar

1. Abre Chrome y ve a `chrome://extensions/`
2. Activa el **Modo Desarrollador** (arriba a la derecha)
3. Si es nueva instalación: haz clic en **"Cargar descomprimida"** y selecciona `oraculo-nueva-eternia/chrome-extension/`
4. **Si ya la tenías instalada:** pulsa el botón **Actualizar / Recargar (↻)** en la tarjeta de la extensión para aplicar los nuevos permisos de eBay.es, SmythsToys y Fantasía Personajes.

## Configuración

1. Haz clic en el icono de la extensión (👁️)
2. Configura la URL del servidor:
   - Producción OCI: `https://tu-dominio-o-url`
   - Local: `http://localhost:8000`
3. Configura la Clave de la Extensión (`EXTENSION_API_KEY` de tu `.env`, clave de bajo privilegio que solo habilita `POST /api/wallapop/import`).
4. Pulsa **Guardar Configuración**.

## Cómo Funciona

1. Abre cualquiera de las 5 tiendas soportadas y busca artículos MOTU Origins (p.ej. `masters of the universe origins`).
2. Aparecerá un botón dorado en la esquina inferior derecha (`Enviar SmythsToys`, `Enviar Ebay.es`, etc.) con el contador de artículos detectados.
3. Al hacer clic:
   - **Ofertas nuevas relevantes** entran al **Purgatorio** con su `shop_name` correcto y su estado de stock.
   - **Ofertas ya vinculadas en catálogo o pendientes en Purgatorio** actualizan automáticamente su precio actual, disponibilidad y registran un nuevo punto en el **histórico de precios (`price_history`)** para tus estadísticas de volatilidad.
   - Artículos **vintage (años 80)** o de marcas ajenas se filtran automáticamente.
