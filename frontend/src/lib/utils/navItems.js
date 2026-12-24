// Docuboto — Sistema de Gestión Documental Electrónico de Archivo (SGDEA).
// Desarrollo original de Orpyca; adaptado a partir de Orfeo bajo licencia GPL.
// Contacto: aurigadl@gmail.com
//
// Software libre: este archivo se distribuye bajo la Licencia Pública General
// Affero de GNU (AGPL) versión 3 o, a su elección, cualquier versión posterior,
// conservando los términos de la GPL del Orfeo original del que deriva. Se entrega
// SIN GARANTÍA ALGUNA. Véase el archivo LICENSE y <https://www.gnu.org/licenses/>.

/**
 * navItems.js — Catálogo único de ítems de navegación + su filtro RBAC.
 *
 * Extraído de SidebarNav.svelte para que el módulo 04 "Favoritos" del
 * Dashboard (Sistema de Diseño §10) pueda resolver los mismos destinos
 * autorizados sin duplicar el catálogo NAV_ITEMS ni su lógica de gateo.
 * SidebarNav.svelte y el Dashboard consumen esta MISMA fuente — nunca
 * copiarla.
 *
 * - permission: se muestra si el usuario tiene ese permiso (string)
 * - permissions: se muestra si el usuario tiene AL MENOS UNO de esos permisos
 * - minLevel: con `permission`, exige además ese nivel CRUD (`permission_levels`)
 * - role: se muestra si el usuario tiene ese rol (string)
 * - group: bloque del menú (`NAV_GRUPOS`)
 * - badge: contador que lleva el ítem (`$lib/stores/pendientes.js`)
 * - ocultoEnVentanilla: no se enseña a quien solo radica (`esVentanilla`). La
 *   dirección sigue abierta: es orden, no permiso.
 * - Si no hay permission/permissions/role, el ítem es público (dashboard, etc.)
 */

import { ROUTES } from "./config.js";
import { esVentanilla } from "./inicioPorPerfil.js";

/** Bloques del menú, en orden (CR-001 UI-61, ADR-057 §1). */
export const NAV_GRUPOS = [
  { id: "trabajo", label: "Trabajo" },
  { id: "archivo", label: "Archivo" },
  { id: "administracion", label: "Administración" },
];

export const NAV_ITEMS = [
  {
    label: "Panel principal",
    href: ROUTES.dashboard,
    group: "trabajo",
    ocultoEnVentanilla: true,
    icon: "fas fa-home",
  },
  {
    label: "Bandeja",
    href: ROUTES.bandeja,
    group: "trabajo",
    badge: "bandeja",
    icon: "fas fa-inbox",
    // D-07: 'VER_BANDEJA' no existe en el catálogo RBAC (migración 004).
    // La bandeja es la pantalla base de cualquier operador que trabaja con radicados.
    // Se gatea por PERM_RADI (permiso base de radicación): todo operador activo lo tiene.
    permission: "PERM_RADI",
  },
  {
    label: "Radicar",
    href: ROUTES.radicar,
    group: "trabajo",
    icon: "fas fa-file-import",
    // La página permite PERM_RADI_ENTRADA || PERM_RADI_SALIDA || PERM_RADI_INTERNO (ADR-013)
    permissions: ["PERM_RADI_ENTRADA", "PERM_RADI_SALIDA", "PERM_RADI_INTERNO"],
  },
  {
    label: "Expedientes",
    href: ROUTES.expedientes,
    group: "archivo",
    icon: "fas fa-folder-open",
    // D-07: 'VER_EXPEDIENTES' → USUA_PERM_EXPEDIENTE (migración 004)
    permission: "USUA_PERM_EXPEDIENTE",
  },
  {
    label: "Búsqueda",
    href: ROUTES.busqueda,
    group: "trabajo",
    icon: "fas fa-search",
    // D-07: 'BUSCAR_DOCUMENTOS' no existe en el catálogo RBAC.
    // La búsqueda es consulta de radicados; se gatea por PERM_RADI igual que la bandeja.
    permission: "PERM_RADI",
  },
  {
    label: "Reportes",
    href: ROUTES.reportes,
    group: "trabajo",
    icon: "fas fa-chart-bar",
    // D-07: 'VER_REPORTES' → SGD_PERM_ESTADISTICA (migración 004)
    permission: "SGD_PERM_ESTADISTICA",
  },
  {
    label: "Correo",
    href: ROUTES.correo,
    group: "trabajo",
    icon: "fas fa-envelope-open-text",
    // `PERM_RADI`, el MISMO permiso que la bandeja de correo del backend: quien
    // trabaja el correo recibido es la unidad de correspondencia, no un
    // administrador.
    //
    // Este ítem existe porque hasta ahora **no había ninguna forma de llegar**:
    // la única entrada a `/correo/{id}` era un botón dentro de
    // `/admin/correo`, que exige `USUA_PERM_ADMIN`. La pantalla estaba escrita
    // y gateada para un público que no podía alcanzarla.
    permission: "PERM_RADI",
  },
  {
    label: "Borradores",
    href: ROUTES.borradores,
    group: "trabajo",
    ocultoEnVentanilla: true,
    icon: "fas fa-file-alt",
    // PERM_RADI: mismo permiso que bandeja; todo operador que radica gestiona borradores.
    permission: "PERM_RADI",
  },
  {
    label: "Envíos",
    href: ROUTES.envios,
    group: "trabajo",
    icon: "fas fa-truck",
    // PERM_RADI_SALIDA: solo operadores de salida gestionan envíos postales (T-12e).
    permission: "PERM_RADI_SALIDA",
  },
  {
    label: "Firmas",
    href: ROUTES.firmas,
    group: "trabajo",
    badge: "firmas",
    icon: "fas fa-signature",
    // PERM_FIRMA: firmantes de la cadena de firma electrónica (T-12d, E06).
    permission: "PERM_FIRMA",
  },
  {
    label: "Resolver anulaciones",
    href: ROUTES.anulaciones,
    group: "trabajo",
    icon: "fas fa-ban",
    // PERM_PANU_CODI: aprobador de anulación de radicados — rol distinto del
    // solicitante (que usa PERM_SOL_ANULAR desde /bandeja). Cola de trabajo
    // propia (Fase 0, cierre de desfase API↔UI).
    permission: "PERM_PANU_CODI",
  },
  {
    label: "Resolver desclasificaciones",
    href: ROUTES.desclasificaciones,
    group: "trabajo",
    icon: "fas fa-unlock-alt",
    // PERM_RECLASIFICAR crud >= 4: la cola de la SEGUNDA persona (ADR-039). Con
    // el nivel de escritura (3) no se ve: el backend responde 403 a la cola.
    permission: "PERM_RECLASIFICAR",
    minLevel: 4,
  },
  {
    label: "Archivo físico",
    href: ROUTES.archivoFisico,
    group: "archivo",
    icon: "fas fa-box-archive",
    // USUA_PERM_EXPEDIENTE: gestión de expedientes/archivo (migración 004)
    permission: "USUA_PERM_EXPEDIENTE",
  },
  {
    label: "Transferencias",
    href: ROUTES.transferencias,
    group: "archivo",
    icon: "fas fa-exchange-alt",
    permission: "USUA_PERM_EXPEDIENTE",
  },
  {
    label: "Administración",
    href: ROUTES.admin,
    group: "administracion",
    icon: "fas fa-cog",
    // I11 (revisión UX): antes gateado por `role: "tenant_admin"`, un eje
    // INDEPENDIENTE del que aplica de verdad el backend. Todas las subrutas
    // reales (/admin/plantillas, /admin/flujos/reglas, /admin/flujos/reasignacion)
    // y el propio admin/+page.svelte exigen USUA_PERM_ADMIN — el rol Keycloak
    // `tenant_admin` no otorga ese permiso automáticamente (no hay mapeo
    // rol→permiso en auth-service, ADR-013: los permisos viven en
    // `auth_permissions`/asignación por usuario). Con el gate por rol, un
    // tenant_admin sin la asignación de permiso veía el enlace y aterrizaba en
    // "Sin permisos de administración" — enlace muerto. Unificado al mismo eje
    // que ya usa `admin/+page.svelte::ADMIN_AREAS`.
    permission: "USUA_PERM_ADMIN",
  },
  {
    label: "Plantillas",
    href: ROUTES.adminPlantillas,
    group: "administracion",
    icon: "fas fa-copy",
    // USUA_PERM_ADMIN: gestión de plantillas de contenido (T-12c, D-11)
    permission: "USUA_PERM_ADMIN",
  },
  {
    label: "Flujos y reglas",
    href: ROUTES.adminFlujosReglas,
    group: "administracion",
    icon: "fas fa-diagram-project",
    // USUA_PERM_ADMIN: administración de reglas de enrutamiento automático y
    // reasignación en cascada (E05, /admin/flujos).
    permission: "USUA_PERM_ADMIN",
  },
  {
    label: "Claves de firma",
    href: ROUTES.adminSeguridadClaves,
    group: "administracion",
    icon: "fas fa-key",
    // USUA_PERM_ADMIN: gate REAL del backend en
    // `POST /auth/admin/users/{user_id}/signing-key/revoke`
    // (admin_router de services/auth-service/app/routers/signing_key.py,
    // `dependencies=[Depends(require_permission("USUA_PERM_ADMIN"))]`
    // a nivel de router). Revocación administrativa de la credencial PKI
    // de OTRO usuario (Fase 3, cierre de desfase API↔UI).
    permission: "USUA_PERM_ADMIN",
  },
  {
    label: "Preservación",
    href: ROUTES.adminPreservacion,
    group: "archivo",
    icon: "fas fa-shield-halved",
    // En «Archivo» y no en «Administración»: la lleva quien gestiona expedientes, y
    // aquel grupo solo lo ve quien administra.
    // USUA_PERM_EXPEDIENTE: gate real de lectura del plan/pendientes de
    // preservación (storage-service `preservacion.py` + archive-service
    // `indice.py`); el reintento de sellado exige además PERM_FIRMA. La faceta de sellos de
    // archivo (C-6) la lee USUA_PERM_ADMIN con nivel >= 3, que también abre el área
    // (decisión de cierre del lote C; mismo criterio que `ADMIN_AREA_MIN_LEVEL`).
    permissions: ["USUA_PERM_EXPEDIENTE", "USUA_PERM_ADMIN"],
    minLevels: { USUA_PERM_ADMIN: 3 },
  },
];

/**
 * Filtra `NAV_ITEMS` (o cualquier catálogo con la misma forma) contra los
 * permisos/roles vigentes del JWT. Pura — sin acceso a stores — para que
 * SidebarNav y el Dashboard obtengan exactamente el mismo resultado a partir
 * de los mismos arrays de permisos/roles.
 *
 * A quien solo radica se le quita además lo que no es de su tarea: 5 destinos o
 * menos (CR-001 UI-61).
 *
 * @template {{ocultoEnVentanilla?: boolean, permission?: string, permissions?: string[], role?: string, minLevel?: number, minLevels?: Record<string, number>}} T
 * @param {T[]} items
 * @param {string[]} permissions
 * @param {string[]} roles
 * @param {Record<string, number>} [levels] `permission_levels`; sin él, `minLevel` falla cerrado
 * @returns {T[]}
 */
export function filterVisibleNavItems(items, permissions, roles, levels = {}) {
  const ventanilla = esVentanilla(permissions);
  return items.filter((item) => {
    if (ventanilla && item.ocultoEnVentanilla) return false;
    if (item.permissions) {
      // `minLevels`: nivel CRUD mínimo POR permiso (los que no figuran entran con cualquiera).
      return item.permissions.some(
        (p) =>
          permissions.includes(p) &&
          (item.minLevels?.[p] === undefined || (levels?.[p] ?? 0) >= item.minLevels[p]),
      );
    }
    if (item.permission) {
      if (!permissions.includes(item.permission)) return false;
      if (item.minLevel !== undefined) return (levels?.[item.permission] ?? 0) >= item.minLevel;
      return true;
    }
    if (item.role) return roles.includes(item.role);
    return true;
  });
}

/**
 * Reparte los ítems visibles en los bloques del menú; un bloque vacío no sale.
 * @template {{group?: string}} T
 * @param {T[]} items
 * @returns {{ id: string, label: string, items: T[] }[]}
 */
export function agruparNavItems(items) {
  return NAV_GRUPOS.map((g) => ({ ...g, items: items.filter((i) => i.group === g.id) })).filter(
    (g) => g.items.length > 0,
  );
}
