#!/bin/sh
# OrpycaMCP — Sistema de Gestión Documental Electrónico de Archivo (SGDEA).
# Desarrollo original de Orpyca; adaptado a partir de Orfeo bajo licencia GPL.
# Contacto: aurigadl@gmail.com
#
# Software libre: este archivo se distribuye bajo la Licencia Pública General
# Affero de GNU (AGPL) versión 3 o, a su elección, cualquier versión posterior,
# conservando los términos de la GPL del Orfeo original del que deriva. Se entrega
# SIN GARANTÍA ALGUNA. Véase el archivo LICENSE y <https://www.gnu.org/licenses/>.
#
# Introspección OAuth2 de PRUEBAS (RFC 7662) para el XOAUTH2 de Dovecot.
# Un solo token válido, para un solo usuario. Dovecot manda `token=<token>`.
cuerpo=$(head -c "${CONTENT_LENGTH:-0}")
activo=false
[ "$cuerpo" = "token=tok-imap-pruebas" ] && activo=true
printf 'Content-Type: application/json\r\n\r\n'
printf '{"active": "%s", "username": "oauth@pruebas.test"}\n' "$activo"
