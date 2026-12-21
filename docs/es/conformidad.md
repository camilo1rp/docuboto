# Conformidad

Lista de obligaciones normativas del SGDEA. Sustituye a [roadmap.md](historia/roadmap.md) (ADR-055 §6).

Una fila es una obligación. **Demostrado** solo si la columna Prueba nombra un test que existe. Si el código está y no hay test, la fila dice `no demostrado`. El guardián `shared/tests/test_conformidad_nombra_pruebas_que_existen.py` comprueba que cada prueba nombrada existe y que cada archivo citado está en el árbol.

Esto no es un concepto jurídico. Distingue lo que el software sostiene de lo que la entidad adopta, publica o responde.

## Archivo y radicación

| Obligación | Norma | Archivo | Prueba |
|---|---|---|---|
| El número de radicado no se enmienda | Acuerdo AGN 001/2024 art. 4.2.3 | `services/docuboto/document/services/document_service.py` | `test_update_immutable_tracking_number` |
| Radicar exige tipo documental y dependencia | Acuerdo AGN 001/2024 art. 4.2.3 | `services/docuboto/document/core/datos_minimos.py` | `test_sin_tipo_documental_es_422` |
| La TRD se elabora, versiona y convalida | Ley 594/2000 art. 24; Acuerdo AGN 001/2024 Título 5 | `services/docuboto/archive/services/archive_service.py` | `test_convalidar_desde_aprobada_derogates_previa_and_repoints_fks` |
| Cerrar un expediente aplica la disposición de su serie | Ley 594/2000 arts. 24-26 | `services/docuboto/archive/services/archive_service.py` | `test_close_applies_trd_disposition` |
| El índice electrónico del expediente es versionado y verificable | Acuerdo AGN 001/2024 art. 4.3.2 | `services/docuboto/archive/services/index_service.py` | `test_verify_intact` |
| El foliado se escribe; no se infiere | Acuerdo AGN 001/2024 (foliación del expediente) | `services/docuboto/archive/core/foliado.py` | `test_foliado_unfoliated_returns_409` |
| Convalidar una serie exige su plantilla de metadatos | Acuerdo AGN 001/2024 (metadatos del expediente) | `services/docuboto/archive/services/archive_service.py` | `test_convalidar_sin_plantilla_es_409` |
| Radicar exige plantilla del tipo documental | Acuerdo AGN 001/2024 (metadatos mínimos) | `services/docuboto/document/services/document_service.py` | `test_create_document_without_template_is_422` |
| La transferencia primaria exige expediente cerrado e índice firmado | Acuerdo AGN 001/2024 Título 4 Cap. 4 | `services/docuboto/archive/services/transferencia_service.py` | `test_recibir_sin_indice_firmado_409` |
| El FUID acompaña la transferencia | Decreto 1080/2015; Acuerdo AGN 001/2024 | `services/docuboto/archive/services/transferencia_service.py` | `test_transferencia_fuid` |
| La eliminación se publica antes de avalarse | Acuerdo AGN 001/2024 art. 4.5.4 | `services/docuboto/archive/routers/public_eliminacion.py` | `test_el_inventario_publicado_se_ve_SIN_autenticar` |
| Cada anexo lleva SHA-256 | Ley 527/1999 (integridad del mensaje de datos) | `services/docuboto/storage/services/storage_service.py` | `test_upload_file_success` |
| El `audit_log` es append-only | Ley 594/2000 (trazabilidad) | `services/docuboto/migrations/global/030_audit_log.sql` | `test_compute_hash_chains_on_prev` |
| Cada entidad opera en su schema | aislamiento por tenant (ADR-002, ADR-044) | `shared/orpycamcp_common/database.py` | `test_ningun_search_path_lleva_mas_de_un_schema` |

## Transparencia y reserva

| Obligación | Norma | Archivo | Prueba |
|---|---|---|---|
| Publicar CCD, TRD, TVD y PINAR vigentes, sin sesión | Ley 1712/2014 arts. 9 y 13; Decreto 1080/2015 art. 2.8.2.5.8 | `services/docuboto/archive/routers/public_instruments.py` | `test_una_serie_se_sirve_sin_sesion_sin_cosecha_y_sin_cache` |
| Publicar la TCA de lo que rige | Ley 1712/2014; ADR-055 §2 | `services/docuboto/archive/routers/public_instruments.py` | `test_la_tca_publica_sale_con_su_causal_y_sin_ids` |
| Publicar el índice de clasificados y reservados | Ley 1712/2014 art. 20; DUR 1081/2015 arts. 2.1.1.5.2.1 y 2.1.1.5.2.2 | `services/docuboto/archive/routers/public_indice.py` | `test_endpoint_publico_devuelve_filas_sin_autenticar_y_sin_el_interruptor_de_cosecha` |
| El índice público no revela número, asunto ni fundamento libre | Ley 1712/2014 art. 20; DUR 1081/2015 art. 2.1.1.5.2.2 | `services/docuboto/archive/schemas/indice_clasificados.py` | `test_agrupa_por_serie_subserie_y_causal_sin_conteos_ni_identificadores` |
| Las causales de reserva son el catálogo cerrado de los arts. 18 y 19 | Ley 1712/2014 arts. 18 y 19 | `services/docuboto/document/core/causales_reserva.py` | `test_el_check_de_radicados_lista_exactamente_el_catalogo` |
| El tope de 15 años de la reserva corre desde la generación | Ley 1712/2014 art. 22; DUR 1081/2015 art. 2.1.1.4.2.3 | `services/docuboto/document/core/causales_reserva.py` | `test_el_tope_se_mide_desde_la_generacion_no_desde_la_clasificacion` |
| Bajar desde clasificada exige una segunda persona | decisión de producto (ADR-039); la Ley 1712 exige motivación escrita | `services/docuboto/document/services/desclasificacion_service.py` | `test_aprobar_la_propia_es_409_separacion_de_funciones` |
| El índice del DUR 1081 publica los trece campos de cada información calificada | DUR 1081/2015 art. 2.1.1.5.2.2 | `services/docuboto/archive/schemas/indice_clasificados.py` | no demostrado |
| El vencimiento de la reserva desclasifica de oficio | Ley 1712/2014 art. 22 | `services/docuboto/document/core/causales_reserva.py` | no demostrado |

## Datos personales, ventanilla y plazos

| Obligación | Norma | Archivo | Prueba |
|---|---|---|---|
| La ventanilla no radica sin autorización de tratamiento | Ley 1581/2012 arts. 9 y 12 | `services/docuboto/document/routers/public.py` | `test_sin_autorizacion_de_tratamiento_no_se_radica` |
| La constancia de autorización guarda versión, instante e IP firmada | Ley 1581/2012; ADR-031 | `services/docuboto/document/services/ventanilla_service.py` | `test_la_constancia_de_consentimiento_viaja_con_version_instante_e_ip` |
| Un reintento de la ventanilla no gasta otro consecutivo | Acuerdo AGN 001/2024 art. 4.2.3 | `services/docuboto/document/services/ventanilla_service.py` | `test_un_reintento_con_la_misma_clave_devuelve_el_mismo_radicado` |
| El vencimiento se calcula con los días que declara la entidad | Ley 1755/2015 art. 14 (el término lo aplica la entidad) | `services/docuboto/document/services/document_service.py` | `test_create_document_with_response_days_sets_due_date` |
| Publicar el PGD junto a los demás instrumentos | Ley 594/2000 art. 21; Decreto 1080/2015 art. 2.8.2.5.12 | — | no demostrado |

## Conservación y retención legal

| Obligación | Norma | Archivo | Prueba |
|---|---|---|---|
| Una retención legal por motivo bloquea la disposición mientras siga vigente | Ley 594/2000; ADR-043 | `services/docuboto/archive/services/retencion_legal_service.py` | `test_levantar_con_otro_hold_activo_no_libera_s3` |
| El hold de derechos humanos y memoria histórica no lo levanta el calendario de la TRD | Acuerdo AGN 001/2024 art. 9.1.2.2; Ley 594/2000 arts. 19 parágrafo 2 y 49 | `services/docuboto/archive/schemas/retencion_legal.py` | `test_levantar_ddhh_exige_el_acto_de_la_autoridad_explicado` |
| El acta de eliminación se conserva | Acuerdo AGN 001/2024 art. 4.5.4 num. 7 | `services/docuboto/archive/services/eliminacion_acta.py` | `test_el_xml_es_determinista_byte_a_byte` |

## Firma

| Obligación | Norma | Archivo | Prueba |
|---|---|---|---|
| El índice del expediente se firma al cierre | Acuerdo AGN 001/2024 art. 4.3.2; Ley 527/1999 | `services/docuboto/archive/services/archive_service.py` | `test_firmar_indice_marca_firmado` |
| Una firma alterada no verifica | Ley 527/1999 | `services/docuboto/signature/providers/local.py` | `test_verify_with_firma_invalid_signature` |
