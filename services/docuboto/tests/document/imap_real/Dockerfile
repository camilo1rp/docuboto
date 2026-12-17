# OrpycaMCP — Sistema de Gestión Documental Electrónico de Archivo (SGDEA).
# Desarrollo original de Orpyca; adaptado a partir de Orfeo bajo licencia GPL.
# Contacto: aurigadl@gmail.com
#
# Software libre: este archivo se distribuye bajo la Licencia Pública General
# Affero de GNU (AGPL) versión 3 o, a su elección, cualquier versión posterior,
# conservando los términos de la GPL del Orfeo original del que deriva. Se entrega
# SIN GARANTÍA ALGUNA. Véase el archivo LICENSE y <https://www.gnu.org/licenses/>.
#
# Un IMAP de verdad para `tests/document/integration/test_imap_real_integration.py`
# (job `document-imap-real`; en local, `./scripts/ci-local.sh imap`).
#
# Dovecot anuncia MOVE y UIDPLUS solo tras el login y no cita los nombres en LIST:
# justo lo que un doble de pruebas escrito por nosotros nunca haría. Unos 64 MB.
# Solo para pruebas: texto plano, sin TLS, una contraseña y un token fijos.
#
# XOAUTH2 en Dovecot 2.4 exige validar el token contra un servicio de
# introspección; lo hace un CGI de busybox en la misma imagen (`introspeccion.cgi`),
# escuchando solo en 127.0.0.1.
FROM alpine:3.24
RUN apk add --no-cache dovecot busybox-extras \
 && adduser -D -u 5000 vmail \
 && mkdir -p /srv/mail /www/cgi-bin \
 && chown vmail /srv/mail
COPY dovecot.conf /etc/dovecot/dovecot.conf
COPY --chmod=755 introspeccion.cgi /www/cgi-bin/introspeccion
EXPOSE 143
CMD ["sh", "-c", "busybox-extras httpd -p 127.0.0.1:8080 -h /www && exec dovecot -F"]
