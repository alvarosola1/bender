# Bender — Design system

> Fuente única de verdad visual: `app/static/tokens.css`. Si un valor no está
> ahí, no se usa en el front. El mockup de referencia está en
> `docs/design/mockups.html` (HTML estático, sin conectar a la API).

## 1. Identidad

“Bender becario de Futurama” entendido como **robot industrial serio**:
metálico, oscuro, preciso y ligeramente divertido por el ámbar, sin
caricatura, sin gradientes de colores vivos y sin texto infantil.

- **Forma:** paneles planos, bordes finos, radios moderados (máx. 16 px en
  tarjetas de contenedor), avatar circular metálico.
- **Voz visual:** monoespaciada para estado y comandos (`> bender status`),
  sans neutra para el resto. Nunca la mono como texto largo.
- **Evitar:** neones, púrpuras, degradados magenta-azul, sombras de colores.

## 2. Auditoría de la versión actual (28-dic-2026, commit `b82a2ed`)

| Vista | Estado real | Hallazgo |
|---|---|---|
| Login (`/login`) | Funcional | Usa el CSS compartido; sin logo ni jerarquía propia. |
| Home / nueva reunión | Funcional parcial | Solo un formulario de enlace y `alert()` al crear. Sin estado del bot, sin historial. |
| Histórico | **Stub** | Solo dice “Usa Configuración para ver el MCP”. Sin lista ni detalle. |
| Configuración | Parcial | Solo muestra el snippet MCP. Sin edición de variables. |
| Dashboard / logs / detalle de reunión | **No existen** | — |

Estilo actual: `app/static/style.css` de 13 líneas, 8 tokens sueltos
(`--bg:#0f1a26`, `--accent:#f2a541`, …), sin `tokens.css`, sin Tailwind,
tipografía `system-ui`, sin estados hover/focus/disabled definidos
(solo `:focus-visible` global), sin breakpoints más allá de 600 px.
**Conclusión:** el sistema de abajo no cambia la paleta de fondo ya
funcionante, la ordena y la amplía.

## 3. Color

### 3.1 Reglas

1. Oscuro por defecto (`data-theme="dark"`). La variante clara solo se
   activa explícitamente con `data-theme="light"`; no se sigue
   automáticamente `prefers-color-scheme`.
2. Texto principal y fondos siempre con contraste AA (≥ 4.5:1 para texto
   normal, ≥ 3:1 para grande). En oscuro, `--text #eef4f8` sobre
   `--bg #070d14` supera ampliamente el umbral; en claro,
   `--text #0b141f` sobre `#f4f6f8` también.
3. El verde fósforo **solo** se usa para estado de terminal, éxito y
   confirmaciones. El ámbar es el único acento de acción.
4. Los colores de estado no se usan solos: siempre van acompañados de
   texto o punto.

### 3.2 Paleta

| Rol | Oscuro | Claro |
|---|---|---|
| Fondo de app | `#070d14` | `#f4f6f8` |
| Fondo elevado (páginas, modales) | `#0f1a26` | `#ffffff` |
| Superficie (tarjetas) | `#162635` | `#ffffff` |
| Superficie hover / activa | `#1c3247` / `#22394f` | `#eef2f5` / `#e2e8ed` |
| Borde / borde fuerte | `#2a425a` / `#3d5a75` | `#d3dde5` / `#aebfcb` |
| Texto / texto atenuado / tenue | `#eef4f8` / `#9fb3c8` / `#5c7a93` | `#0b141f` / `#4d6478` / `#7a8fa3` |
| Acento (CTA) | `#f5b544` (hover `#ffd166`, activo `#e89b1c`) | `#c47f0e` |
| Fósforo (terminal/ok) | `#4ade80` (brillante `#7dffb0`) | `#15803d` |
| Cromo (gradiente decorativo) | `#cbd8e4` → `#5c7a93` | `#33475c` → `#7a8fa3` |

### 3.3 Estados

| Estado | Color de texto/punto (oscuro) | Fondo tenue | Uso |
|---|---|---|---|
| `ok` | `#4ade80` | `rgb(74 222 128 / .12)` | Bot online, guardado correcto |
| `warning` | `#fbbf24` | `rgb(251 191 36 / .12)` | Cola, aviso de reinicio |
| `error` | `#f87171` | `rgb(248 113 113 / .12)` | Fallo, campo incorrecto |
| `idle` | `#9fb3c8` | `rgb(159 179 200 / .12)` | Sin actividad, en espera |
| `joined` | `#7dd3fc` | `rgb(125 211 252 / .12)` | Unido a la reunión |
| `recording` | `#f87171` | `rgb(248 113 113 / .12)` | Grabando (siempre con texto) |
| `processing` | `#fbbf24` | `rgb(251 191 36 / .12)` | Transcribiendo/resumiendo |

## 4. Tipografía

- **Display / mono (identidad):** `JetBrains Mono`, fallback
  `ui-monospace, Menlo, Consolas, monospace`. Solo para: títulos de
  sección de estado, comandos, hashes, IDs, etiquetas de estado en
  mayúsculas. Nunca para párrafos.
- **UI:** `Inter`, fallback `system-ui, -apple-system, "Segoe UI", Roboto`.
  Cualquier texto legible.
- **Escala** (proporción 1.25, rem — definida en `tokens.css`):

| Token | Tamaño | Uso |
|---|---|---|
| `--text-display` | 2.5 rem | Solo portada de error/vacío excepcional |
| `--text-h1` | 2 rem | Título de página |
| `--text-h2` | 1.5 rem | Título de sección |
| `--text-h3` | 1.125 rem | Subsección / encabezado de tarjeta |
| `--text-body` | 1 rem | Texto normal |
| `--text-small` | 0.875 rem | Texto secundario |
| `--text-caption` | 0.8125 rem | Ayuda de campo |
| `--text-micro` | 0.75 rem | Etiquetas de estado (mayúsculas, `letter-spacing: .06em`) |

- **Pesos:** 400 texto, 600 etiquetas/encabezados de campo, 700 botones y
  títulos. Prohibido peso 800+ en UI.
- **Carga:** las fuentes se cargan desde Google Fonts con `display=swap`;
  si no hay red, se usa el fallback sin romper el layout.

## 5. Espaciado, radios, sombras y bordes

- **Espaciado:** base 4 px. Solo se usan múltiplos de 4 (`--space-1` a
  `--space-16` en `tokens.css`); el espaciado de layout es múltiplo de 8
  (`--space-2`, `--space-4`, `--space-6`, `--space-8`, …). Nunca valores
  arbitrarios como `13px`.
- **Radios:** `--radius-xs 4px`, `-sm 6px`, `-md 8px` (inputs y botones),
  `-lg 12px` (tarjetas), `-xl 16px` (contenedores de pantalla), `-full`
  (badges y puntos).
- **Bordes:** 1 px sólido con `--border`; `--border-strong` solo en
  hover de superficies interactivas. Prohibido borde doble o punteado en
  UI (el punteado solo en zonas de “vacío” decorativas).
- **Sombras:** solo en oscuro (`--shadow-sm/md/lg`) y para elevar
  elementos sobre el fondo; las tarjetas planas no llevan sombra, solo
  borde. En claro las sombras son más suaves.

## 6. Componentes

Todos consumen `tokens.css`. Los estados `hover`, `focus` y `disabled`
son obligatorios en todo elemento interactivo.

### Botones

- **Primario:** fondo `--accent`, texto `--text-on-accent`, peso 700.
  Hover: `--accent-hover`; activo: `--accent-active`; foco: anillo de
  2 px `--focus-ring` con offset 2 px; desactivado: opacidad 0.5, sin
  cursor de puntero.
- **Secundario:** transparente, borde `--border`, texto `--text`.
  Hover: fondo `--surface-hover`.
- **Ghost:** sin borde ni fondo; texto `--text-muted`; hover: texto
  `--text` y fondo `--surface-hover`.
- **Destructivo:** texto y borde `--status-error`; hover: fondo
  `--status-error-bg`.
- **Tamaños:** `sm` (padding `.4rem .75rem`, texto 0.875 rem), `md`
  (`.6rem 1rem`, texto 1 rem — por defecto), `lg` (`.8rem 1.25rem`).
- **Loading:** el botón muestra un spinner de 16 px y queda
  `disabled`; nunca se duplica la acción.

### Campos de texto, contraseña, URL y select

- Fondo `--surface-inset`, borde 1 px `--border`, radio 8 px,
  padding `.6rem .7rem`, altura mínima 44 px (objetivo táctil).
- Hover: borde `--border-strong`. Foco: borde `--accent` y anillo
  `--focus-ring` de 2 px. Error: borde `--status-error` y mensaje en
  `--text-small` con `--status-error`.
- Etiqueta siempre visible, encima del campo, peso 600, nunca solo
  `placeholder`.

### Toggle y slider

- Toggle: pista 44×24 px, radio completo; apagado `--surface-active`,
  encendido `--status-ok` (verde fósforo oscuro, `#16a34a`). Foco con
  anillo visible.
- Slider: pista 4 px `--border`, pulgar 20 px circular `--accent`;
  valor numérico siempre visible junto al control.

### Tarjetas

- Fondo `--surface`, borde 1 px `--border`, radio 12 px, padding 1rem.
  Sin sombra. Encabezado de tarjeta con `--text-h3` y, si hay acción,
  alineada a la derecha.

### Pestañas (tabs)

- Fila de botones; la activa tiene subrayado de 2 px `--accent` y texto
  `--text`; inactivas `--text-muted`. Hover: `--text`.

### Tablas

- Encabezados en mayúsculas, `--text-micro`, color `--text-muted`,
  borde inferior 1 px. Filas con borde inferior `--border-subtle`.
  Fila hover: fondo `--surface-hover`. En móvil, cada fila se muestra
  como tarjeta (sin columnas ocultas sin alternativa).

### Badges de estado

- Radio completo, borde 1 px, fondo tenue del estado, punto de 8 px del
  color del estado y texto en mayúsculas con `--text-micro`. Nunca solo
  color: siempre texto (`ok`, `warning`, `error`, `idle`, `joined`).

### Toasts

- Abajo a la derecha, fondo `--surface`, borde 1 px, radio 12 px.
  Icono de punto de estado + texto. Duración máxima 4 s; cierre manual
  siempre disponible.

### Modales

- Fondo `--overlay` semitransparente, tarjeta centrada con
  `--bg-elevated`, radio 16 px, `max-width: 32rem`. Cierre con tecla
  `Esc` y clic fuera. Foco atrapado dentro del modal.

### Estados vacíos

- Ilustración mínima (solo tipografía mono `> no hay reuniones` o
  icono lineal), texto explicativo y un botón de acción. Nunca una
  página en blanco.

### Skeletons

- Bloques de radio 8 px con fondo `--surface-hover` y animación de
  opacidad suave (sin brillos). Misma geometría que el contenido real.

### Tooltips

- Fondo `--text-inverse` (en oscuro: claro), texto inverso, radio 6 px,
  padding `.3rem .5rem`, `--text-caption`. Aparecen tras 300 ms de
  hover o foco.

## 7. Layout y navegación

- **Navegación lateral fija** (ancho `--sidebar-width: 15rem`) con
  enlaces: Dashboard, Reuniones, Configuración, Logs. En pantallas
  `< 1024px` se colapsa a iconos (`--sidebar-collapsed-width`); en
  `< 768px` pasa a barra inferior fija.
- **Contenido:** `max-width: 72rem`, padding `1.5rem`. Sin layout de
  dos columnas para contenido principal; las tarjetas de resumen pueden
  ir en rejilla de hasta 3 columnas.
- **Breakpoints:** `mobile < 768px`, `tablet 768–1023px`,
  `desktop ≥ 1024px`. El diseño es móvil-primero: nada de
  `display: none` sin alternativa.
- **Header** de página con título (`--text-h1`) y, si aplica, acción
  principal a la derecha.

## 8. Accesibilidad

- Contraste AA en todo texto.
- Foco visible siempre (`--focus-ring`).
- Todos los campos con `<label>` asociado.
- Objetivo táctil mínimo de 44×44 px.
- Estado de los botones y toggles comunicable por texto/ARIA, no solo
  por color.
- Respeto a `prefers-reduced-motion`: sin animaciones de más de
  200 ms ni transiciones de pulso.

## 9. Cómo usar los tokens

```css
@import url("/static/tokens.css");
/* o, si el servidor lo permite, <link rel="stylesheet" href="/static/tokens.css"> */
```

Después, solo se usan variables:

```css
.btn-primary { background: var(--accent); color: var(--text-on-accent); }
.card { background: var(--surface); border: 1px solid var(--border); }
```

No se permiten valores hex, `px` de espaciado o fuentes literales fuera
de `tokens.css`. Para cambiar el tema se pone
`<html data-theme="light">`; no se duplica la hoja de estilos.

### Equivalente Tailwind (si se adopta)

```js
// tailwind.config.js — solo si el proyecto pasa a Tailwind
module.exports = {
  theme: {
    extend: {
      colors: {
        bg: "var(--bg)",
        surface: "var(--surface)",
        accent: "var(--accent)",
        phosphor: "var(--phosphor)",
        border: "var(--border)",
      },
      fontFamily: {
        sans: ["Inter", "system-ui", "sans-serif"],
        mono: ["JetBrains Mono", "ui-monospace", "monospace"],
      },
    },
  },
};
```

El proyecto actual **no usa Tailwind** (CSS plano de 13 líneas); por eso
el equivalente es orientativo y no se ha aplicado aún.
