"""Propuesta de skills (RB-07, RB-08): novedades del paquete, borrador, validación y versión.

Cada prueba trabaja sobre una copia del catálogo en un directorio temporal: nunca toca
``skills/`` del repositorio.
"""

from __future__ import annotations

import hashlib
import json
import shutil
import subprocess
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace

import pytest
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.types import Command

from basecards.agentes.presentaciones.grafo import PresentacionesDependencies, construir_grafo
from basecards.herramientas.paquete import paquete_validar
from basecards.herramientas.skills import (
    GitVersionador,
    RegistroVersionador,
    SkillError,
    clasificar_cambio,
    etiqueta_skill,
    etiquetar_pendientes,
    siguiente_version,
    skill_derivar,
    skill_descartar_borrador,
    skill_formato_principal,
    skill_mas_parecida,
    skill_probar,
    skill_promover,
    skill_proponer_borrador,
    skill_revertir,
    skill_validar,
    skills_listar,
    versionador_desde_entorno,
)
from basecards.presentaciones.bitacora import BitacoraError, BitacoraJSONL
from basecards.presentaciones.servicio import RedactorPlantilla

RAIZ_REPO = Path(__file__).resolve().parents[2]
NOMBRE = "seguimiento-cosechas"


def huella(carpeta: Path) -> str:
    """sha256 de todos los archivos de una carpeta, para probar que no cambió."""
    digest = hashlib.sha256()
    for archivo in sorted(
        p for p in carpeta.rglob("*") if p.is_file() and "__pycache__" not in p.parts
    ):
        digest.update(archivo.relative_to(carpeta).as_posix().encode())
        # Sin finales de línea: git los cambia al restaurar en Windows.
        digest.update(archivo.read_bytes().replace(b"\r\n", b"\n"))
    return digest.hexdigest()


@pytest.fixture
def catalogo(tmp_path: Path) -> Path:
    raiz = tmp_path / "skills"
    for nombre in (NOMBRE, "rentabilidad"):
        shutil.copytree(
            RAIZ_REPO / "skills" / "aprobadas" / nombre,
            raiz / "aprobadas" / nombre,
            ignore=shutil.ignore_patterns("__pycache__"),
        )
    return raiz


@pytest.fixture
def paquete(tmp_path: Path) -> Path:
    """Cubo mínimo con un producto nuevo y una columna de texto que la skill no conoce."""
    filas = [
        "VINTAGE,MOB,PRODUCT,SEGMENTO_DIGITAL,ACCOUNTS,ENRACCTS,ENRAMTS,OVER30ACCTS,NCLAMTS",
        "202401,0,Oro,App,200,150,1000,0,0",
        "202401,1,Tarjeta Nueva,Web,200,150,1000,15,20",
    ]
    archivo = tmp_path / "paquete.csv"
    archivo.write_text("\n".join(filas) + "\n", encoding="utf-8")
    return archivo


def _version(carpeta: Path) -> str:
    return json.loads((carpeta / "metadata.json").read_text(encoding="utf-8"))["version"]


def test_paquete_validar_detecta_campos_y_categorias(catalogo, paquete) -> None:
    resultado = paquete_validar(catalogo / "aprobadas" / NOMBRE, datos=paquete)

    assert resultado.hay_novedades
    assert resultado.columnas_nuevas["SEGMENTO_DIGITAL"] == {
        "tipo": "catalogo",
        "rol": "dimension",
        "catalogo": "segmento_digital",
        "valores": ["App", "Web"],
    }
    assert resultado.categorias_nuevas == {"PRODUCT": ["Tarjeta Nueva"]}
    assert "STRATEGY" in resultado.columnas_faltantes


def test_paquete_conocido_no_tiene_novedades(catalogo, tmp_path) -> None:
    archivo = tmp_path / "conocido.csv"
    archivo.write_text("VINTAGE,MOB,PRODUCT,ACCOUNTS\n202401,0,Oro,10\n", encoding="utf-8")

    assert not paquete_validar(catalogo / "aprobadas" / NOMBRE, datos=archivo).hay_novedades


def test_borrador_no_toca_aprobadas_y_valida(catalogo, paquete) -> None:
    aprobada = catalogo / "aprobadas" / NOMBRE
    antes = huella(catalogo / "aprobadas")
    novedades = paquete_validar(aprobada, datos=paquete)

    borrador = skill_proponer_borrador(
        NOMBRE,
        "ana",
        motivo="El corte trae el segmento digital y un producto nuevo.",
        columnas_nuevas=novedades.columnas_nuevas,
        categorias_nuevas=novedades.categorias_nuevas,
        raiz=catalogo,
    )

    assert huella(catalogo / "aprobadas") == antes
    ruta = Path(borrador.ruta)
    esperado = siguiente_version(_version(aprobada), "menor")
    assert ruta == catalogo / "borradores" / "ana" / f"{NOMBRE}-{esperado}"
    assert borrador.cambio == "menor"
    assert borrador.validacion["valido"], borrador.validacion["errores"]
    assert skill_validar(ruta, raiz=catalogo).valido

    esquema = json.loads((ruta / "schema.json").read_text(encoding="utf-8"))
    assert esquema["columnas"]["SEGMENTO_DIGITAL"]["catalogo"] == "segmento_digital"
    assert esquema["catalogos"]["segmento_digital"] == ["App", "Web"]
    assert "Tarjeta Nueva" in esquema["catalogos"]["product"]
    metadata = json.loads((ruta / "metadata.json").read_text(encoding="utf-8"))
    assert (metadata["version"], metadata["autor"], metadata["aprobador"]) == (
        esperado,
        "ana",
        "pendiente",
    )
    assert f"## Cambios propuestos en {esperado}" in (ruta / "SKILL.md").read_text(encoding="utf-8")

    diff = borrador.diff
    assert diff["columnas_nuevas"] == ["SEGMENTO_DIGITAL"]
    assert diff["categorias_nuevas"]["product"] == ["Tarjeta Nueva"]
    assert set(diff["archivos"]) >= {"schema.json", "SKILL.md", "metadata.json"}
    assert "metrics.yaml" not in diff["archivos"]


def test_borrador_aparece_solo_para_su_autor(catalogo, paquete) -> None:
    novedades = paquete_validar(catalogo / "aprobadas" / NOMBRE, datos=paquete)
    skill_proponer_borrador(
        NOMBRE,
        "ana",
        motivo="m",
        categorias_nuevas=novedades.categorias_nuevas,
        raiz=catalogo,
    )

    propios = skills_listar(catalogo, incluir_borradores=True, user_id="ana")
    ajenos = skills_listar(catalogo, incluir_borradores=True, user_id="beto")
    borradores = [s for s in propios if s.origen == "borradores"]
    assert [(s.nombre, s.valido) for s in borradores] == [(NOMBRE, True)]
    assert all(s.origen == "aprobadas" for s in ajenos)


def test_metrica_nueva_es_menor_y_formula_cambiada_es_mayor(catalogo) -> None:
    nueva = skill_proponer_borrador(
        NOMBRE,
        "ana",
        motivo="Monto en Over30",
        metricas_nuevas={
            "monto_over30": {
                "descripcion": "Saldo en Over30 entre saldo",
                "numerador": {"sum": "OVER30AMTS"},
                "denominador": {"sum": "ENRAMTS"},
                "formato": "pct2",
            }
        },
        raiz=catalogo,
    )
    assert nueva.cambio == "menor"
    assert nueva.diff["metricas_nuevas"] == ["monto_over30"]
    assert nueva.validacion["valido"], nueva.validacion["errores"]

    cambiada = skill_proponer_borrador(
        NOMBRE,
        "beto",
        motivo="Over30 por saldo",
        metricas_nuevas={
            "tasa_over30": {
                "descripcion": "Saldo en Over30 entre saldo",
                "numerador": {"sum": "OVER30AMTS"},
                "denominador": {"sum": "ENRAMTS"},
                "formato": "pct2",
            }
        },
        raiz=catalogo,
    )
    assert cambiada.cambio == "mayor"
    assert cambiada.diff["metricas_cambiadas"] == ["tasa_over30"]
    assert cambiada.version == siguiente_version(nueva.version_base, "mayor")


def test_borrador_repetido_o_sin_cambios_se_rechaza(catalogo) -> None:
    cambios = {"categorias_nuevas": {"PRODUCT": ["Tarjeta Nueva"]}}
    skill_proponer_borrador(NOMBRE, "ana", motivo="m", raiz=catalogo, **cambios)

    with pytest.raises(SkillError) as repetido:
        skill_proponer_borrador(NOMBRE, "ana", motivo="m", raiz=catalogo, **cambios)
    assert repetido.value.codigo == "E-SKL-071"
    with pytest.raises(SkillError) as vacio:
        skill_proponer_borrador(NOMBRE, "ana", motivo="m", raiz=catalogo)
    assert vacio.value.codigo == "E-SKL-070"
    with pytest.raises(SkillError):
        skill_proponer_borrador("../aprobadas", "ana", motivo="m", raiz=catalogo, **cambios)
    sobrantes = [
        p.name for p in (catalogo / "borradores" / "ana").iterdir() if p.name.startswith(".")
    ]
    assert sobrantes == []


def test_carpeta_con_otra_version_no_valida(catalogo) -> None:
    borrador = skill_proponer_borrador(
        NOMBRE, "ana", motivo="m", categorias_nuevas={"PRODUCT": ["X"]}, raiz=catalogo
    )
    mal = Path(borrador.ruta).with_name(f"{NOMBRE}-9.9.9")
    Path(borrador.ruta).rename(mal)

    resultado = skill_validar(mal, raiz=catalogo)
    assert not resultado.valido
    assert any(h.codigo == "E-SKL-053" for h in resultado.errores)


def test_semver_y_clasificacion() -> None:
    assert siguiente_version("1.2.3", "mayor") == "2.0.0"
    assert siguiente_version("1.2.3", "menor") == "1.3.0"
    assert siguiente_version("1.2.3", "parche") == "1.2.4"
    with pytest.raises(SkillError):
        siguiente_version("1.2", "menor")
    aprobada = RAIZ_REPO / "skills" / "aprobadas" / NOMBRE
    assert clasificar_cambio(aprobada, aprobada) == "parche"


def test_skill_mas_parecida(catalogo) -> None:
    assert skill_mas_parecida({"VINTAGE", "MOB", "OVER30ACCTS"}, catalogo) in {
        NOMBRE,
        "rentabilidad",
    }


# ---------------------------------------------------------------------------
# Pruebas de la skill, promoción y reversión (RB-08), en un repo git temporal
# ---------------------------------------------------------------------------


def _git(repo: Path, *argumentos: str) -> str:
    proceso = subprocess.run(
        ["git", "-C", str(repo), *argumentos], capture_output=True, text=True, check=True
    )
    return proceso.stdout.strip()


@pytest.fixture
def repo(catalogo: Path) -> Path:
    """Repo git temporal con el catálogo y la etiqueta de la versión vigente."""
    if shutil.which("git") is None:
        pytest.skip("git no está instalado")
    raiz = catalogo.parent
    _git(raiz, "init", "--quiet")
    _git(raiz, "config", "user.name", "Pruebas Base Cards")
    _git(raiz, "config", "user.email", "pruebas@basecards.invalid")
    _git(raiz, "config", "commit.gpgsign", "false")
    _git(raiz, "add", "skills")
    _git(raiz, "commit", "--quiet", "-m", "skills iniciales")
    version = _version(catalogo / "aprobadas" / NOMBRE)
    _git(raiz, "tag", "--annotate", etiqueta_skill(NOMBRE, version), "-m", "inicial")
    return raiz


def _proponer(catalogo: Path) -> Path:
    borrador = skill_proponer_borrador(
        NOMBRE,
        "ana",
        motivo="Producto nuevo en el corte",
        categorias_nuevas={"PRODUCT": ["Tarjeta Nueva"]},
        raiz=catalogo,
    )
    return Path(borrador.ruta)


def test_promover_mueve_versiona_y_etiqueta(catalogo, repo) -> None:
    anterior = _version(catalogo / "aprobadas" / NOMBRE)
    borrador = _proponer(catalogo)
    (repo / "ajeno.txt").write_text("cambio de otra persona", encoding="utf-8")

    promocion = skill_promover(borrador, "lider1", raiz=catalogo)

    aprobada = catalogo / "aprobadas" / NOMBRE
    assert promocion.version == siguiente_version(anterior, "menor") == _version(aprobada)
    assert not borrador.exists()
    assert skill_validar(aprobada, raiz=catalogo).valido
    metadata = json.loads((aprobada / "metadata.json").read_text(encoding="utf-8"))
    assert (metadata["aprobador"], metadata["autor"]) == ("lider1", "ana")
    assert metadata["hash_contenido"] == promocion.hash_contenido
    assert promocion.etiqueta == f"skill/{NOMBRE}@{promocion.version}"
    assert _git(repo, "tag", "--list", promocion.etiqueta) == promocion.etiqueta
    assert _git(repo, "rev-list", "-n", "1", promocion.etiqueta) == promocion.commit
    assert (
        _git(repo, "log", "-1", "--format=%s")
        == f"feat(skills): aprobar {NOMBRE}@{promocion.version}"
    )
    assert "Co-Authored-By" not in _git(repo, "log", "-1", "--format=%B")
    cambiados = _git(repo, "show", "--name-only", "--format=", "HEAD").splitlines()
    assert cambiados and all(c.startswith(f"skills/aprobadas/{NOMBRE}/") for c in cambiados)
    assert "ajeno.txt" in _git(repo, "status", "--porcelain")


def test_promover_sin_git_y_etiquetar_despues_en_el_host(catalogo, repo) -> None:
    """En Compose la API aprueba sin git; el commit y la etiqueta se hacen luego en el host."""
    commits = _git(repo, "rev-list", "--count", "HEAD")
    registro = RegistroVersionador(catalogo)

    promocion = skill_promover(_proponer(catalogo), "lider1", raiz=catalogo, versionador=registro)

    aprobada = catalogo / "aprobadas" / NOMBRE
    assert skill_validar(aprobada, raiz=catalogo).valido
    assert NOMBRE in {s.nombre for s in skills_listar(catalogo)}
    assert promocion.commit == "pendiente-git"
    assert _git(repo, "rev-list", "--count", "HEAD") == commits
    assert [p["etiqueta"] for p in registro.pendientes()] == [promocion.etiqueta]
    assert registro.etiqueta_existe(promocion.etiqueta)

    assert etiquetar_pendientes(catalogo) == [promocion.etiqueta]
    assert _git(repo, "tag", "--list", promocion.etiqueta) == promocion.etiqueta
    assert (
        _git(repo, "log", "-1", "--format=%s")
        == f"feat(skills): aprobar {NOMBRE}@{promocion.version}"
    )
    assert registro.pendientes() == []
    assert etiquetar_pendientes(catalogo) == []


def test_versionador_desde_entorno(catalogo, monkeypatch) -> None:
    monkeypatch.delenv("BASECARDS_SKILLS_GIT", raising=False)
    assert versionador_desde_entorno(catalogo) is None
    monkeypatch.setenv("BASECARDS_SKILLS_GIT", "no")
    assert isinstance(versionador_desde_entorno(catalogo), RegistroVersionador)
    with pytest.raises(SkillError, match="E-SKL-075"):
        RegistroVersionador(catalogo).restaurar(catalogo / "aprobadas" / NOMBRE, "x")


def test_promover_dos_veces_no_duplica(catalogo, repo) -> None:
    borrador = _proponer(catalogo)
    primera = skill_promover(borrador, "lider1", raiz=catalogo)
    commits = _git(repo, "rev-list", "--count", "HEAD")

    segunda = skill_promover(borrador, "lider1", raiz=catalogo)

    assert segunda.ya_promovida and segunda.version == primera.version
    assert _git(repo, "rev-list", "--count", "HEAD") == commits


def test_quien_propone_no_aprueba(catalogo, repo) -> None:
    with pytest.raises(SkillError) as exc:
        skill_promover(_proponer(catalogo), "ana", raiz=catalogo)
    assert exc.value.codigo == "E-SKL-074"


def test_borrador_invalido_no_se_promueve(catalogo, repo) -> None:
    borrador = _proponer(catalogo)
    antes = huella(catalogo / "aprobadas")
    (borrador / "metrics.yaml").write_text("metricas: {}\n", encoding="utf-8")

    with pytest.raises(SkillError) as exc:
        skill_promover(borrador, "lider1", raiz=catalogo)
    assert exc.value.codigo == "E-SKL-073"
    assert huella(catalogo / "aprobadas") == antes


def test_si_git_falla_se_restaura_la_version_anterior(catalogo, repo) -> None:
    class GitRoto(GitVersionador):
        def confirmar(self, ruta, mensaje, etiqueta):
            raise SkillError("E-SKL-075", "git no respondió")

    borrador = _proponer(catalogo)
    antes = huella(catalogo / "aprobadas")

    with pytest.raises(SkillError):
        skill_promover(borrador, "lider1", raiz=catalogo, versionador=GitRoto(repo))
    assert huella(catalogo / "aprobadas") == antes
    assert borrador.is_dir()


def test_revertir_vuelve_a_la_etiqueta_anterior(catalogo, repo) -> None:
    aprobada = catalogo / "aprobadas" / NOMBRE
    anterior = _version(aprobada)
    original = huella(aprobada)
    skill_promover(_proponer(catalogo), "lider1", raiz=catalogo)

    commit = skill_revertir(NOMBRE, anterior, motivo="El producto se dio de baja", raiz=catalogo)

    assert _version(aprobada) == anterior
    assert huella(aprobada) == original
    assert _git(repo, "rev-parse", "HEAD") == commit
    assert _git(repo, "log", "-1", "--format=%s").startswith("revert(skills)")
    with pytest.raises(SkillError):
        skill_revertir(NOMBRE, "9.9.9", motivo="x", raiz=catalogo)


def test_skillctl_test_corre_las_pruebas_de_la_skill(catalogo, tmp_path) -> None:
    assert skill_probar(_proponer(catalogo)).ok
    vacia = tmp_path / "sin-pruebas"
    vacia.mkdir()
    assert skill_probar(vacia).codigo == 4


# ---------------------------------------------------------------------------
# El grafo: propuesta, interrupt_skill (lider_riesgo) y reanudación
# ---------------------------------------------------------------------------


def _cfg(user_id: str, *roles: str, hilo: str = "ana:t1:presentaciones") -> dict:
    return {
        "configurable": {
            "thread_id": hilo,
            "user_id": user_id,
            "roles": list(roles),
            "area": "riesgo",
            "propietario": "ana",
        }
    }


ANALISTA = ("ana", "analista")
LIDER = ("lider1", "lider_riesgo")


class Herramientas:
    """Herramientas falsas que registran cada llamada; ninguna toca el disco del repo."""

    def __init__(self, tmp_path: Path, *, novedades: bool = True, pruebas_ok: bool = True):
        self.tmp = tmp_path
        self.novedades = novedades
        self.pruebas_ok = pruebas_ok
        self.llamadas: dict[str, list] = {}
        self.bitacora = BitacoraJSONL(tmp_path / "bitacora.jsonl")

    def _anotar(self, nombre: str, *args) -> None:
        self.llamadas.setdefault(nombre, []).append(args)

    def dependencias(self) -> PresentacionesDependencies:
        def validar(ruta):
            return SimpleNamespace(valido=True, version="1.1.0", errores=[], advertencias=[])

        def paquete(ruta, **_k):
            self._anotar("paquete", ruta)
            if not self.novedades:
                return {"columnas_nuevas": {}, "categorias_nuevas": {}}
            return {"columnas_nuevas": {}, "categorias_nuevas": {"PRODUCT": ["Tarjeta Nueva"]}}

        def proponer(base, autor, **kwargs):
            self._anotar("proponer", base, autor, kwargs["motivo"])
            return {
                "nombre": base,
                "version": "1.1.0",
                "version_base": "1.0.0",
                "cambio": "menor",
                "ruta": str(self.tmp / "borradores" / autor / f"{base}-1.1.0"),
                "base": str(self.tmp / "aprobadas" / base),
                "motivo": kwargs["motivo"],
                "validacion": {"valido": True},
                "diff": {
                    "version_actual": "1.0.0",
                    "version_propuesta": "1.1.0",
                    "cambio": "menor",
                    "categorias_nuevas": {"product": ["Tarjeta Nueva"]},
                    "archivos": {"schema.json": "+ Tarjeta Nueva"},
                },
            }

        def probar(ruta):
            self._anotar("probar", ruta)
            return {"codigo": 0 if self.pruebas_ok else 1, "salida": "1 failed"}

        def deck(ruta, salida, **kwargs):
            self._anotar("deck", ruta, salida)
            return {
                "ruta": str(salida),
                "verificacion": {"discrepancias": 0, "detalle": []},
                "cifras_clave": {"{{m.tasa_over30.202401.MOB6|pct2}}": "2.10%"},
            }

        def promover(ruta, aprobador):
            self._anotar("promover", ruta, aprobador)
            destino = self.tmp / "aprobadas" / NOMBRE
            if not destino.exists():
                shutil.copytree(RAIZ_REPO / "skills" / "aprobadas" / NOMBRE, destino)
            return {
                "nombre": NOMBRE,
                "version": "1.1.0",
                "ruta": str(self.tmp / "aprobadas" / NOMBRE),
            }

        def metricas(ruta, *args, **kwargs):
            self._anotar("metricas", ruta)
            return {"{{m.tasa_ncl.202401.MOB12|pct2}}": 0.02}

        def graficas(**kwargs):
            if kwargs["grafica_id"] == "fuera_intervalo":
                return {"tabla": {"columnas": ["VINTAGE"], "filas": [[202401]]}}
            return {"categorias": ["202401"], "series": {"Observado": [1.0]}}

        def ensamblar(_skill, salida, **_kwargs):
            Path(salida).parent.mkdir(parents=True, exist_ok=True)
            Path(salida).write_bytes(b"pptx")
            return Path(salida)

        def verificar(archivo, *_a, **_k):
            return SimpleNamespace(archivo=Path(archivo), discrepancias=0, detalle=[])

        def registrar(evento):
            self._anotar("bitacora", evento["tipo"], evento["decision"])
            return self.bitacora.registrar(evento)

        return PresentacionesDependencies(
            skill_validar=validar,
            metricas_calcular=metricas,
            graficas_generar=graficas,
            pptx_ensamblar=ensamblar,
            reporte_docx_ensamblar=ensamblar,
            documento_verificar_cifras=verificar,
            documento_convertir=lambda *a, **k: None,
            publicar=lambda origen, destino: destino,
            llm=RedactorPlantilla(),
            paquete_validar=paquete,
            skill_proponer_borrador=proponer,
            skill_probar=probar,
            skill_promover=promover,
            skill_descartar=lambda ruta: self._anotar("descartar", ruta),
            deck_ejemplo=deck,
            registrar_decision=registrar,
            reloj=lambda: datetime(2026, 12, 1, 12, 0, tzinfo=UTC),
        )


def _entrada_grafo(tmp_path: Path) -> dict:
    return {
        "skill": {"ruta": str(RAIZ_REPO / "skills" / "aprobadas" / NOMBRE), "origen": "aprobadas"},
        "cohorte": "202401",
        "mob_min": 0,
        "mob_max": 6,
        "ruta_pptx": str(tmp_path / "trabajo" / "borrador.pptx"),
        "ruta_salida": str(tmp_path / "trabajo" / "publicado.pptx"),
    }


def _decision(actor: str, decision: str) -> Command:
    return Command(
        resume={
            "decision": decision,
            "aprobador_id": actor,
            "analista_id": actor,
            "aprobado": decision == "aprobar",
            "comentarios": f"{decision} por {actor}",
            "timestamp": "2026-12-01T12:30:00Z",
        }
    )


def _pausa(resultado: dict) -> dict:
    return resultado["__interrupt__"][0].value


@pytest.fixture
def herramientas(tmp_path: Path) -> Herramientas:
    return Herramientas(tmp_path)


def test_campos_nuevos_pausan_para_lider_riesgo_con_todo_lo_que_revisa(
    tmp_path, herramientas
) -> None:
    grafo = construir_grafo(herramientas.dependencias(), checkpointer=InMemorySaver())

    pausa = _pausa(grafo.invoke(_entrada_grafo(tmp_path), config=_cfg(*ANALISTA)))

    assert pausa["tipo"] == "aprobacion_skill"
    assert pausa["requiere_rol"] == "lider_riesgo"
    assert (pausa["version_actual"], pausa["version_propuesta"], pausa["cambio"]) == (
        "1.0.0",
        "1.1.0",
        "menor",
    )
    assert "Tarjeta Nueva" in pausa["motivo"]
    assert pausa["diff"]["archivos"]["schema.json"]
    assert pausa["deck_ejemplo"]["ruta"].endswith(f"{NOMBRE}-1.1.0_ejemplo.pptx")
    assert pausa["verificacion"]["discrepancias"] == 0
    assert pausa["cifras_clave"]
    assert pausa["vence_en"] == "2026-12-04T12:00:00+00:00"
    assert pausa["decisiones"] == ["aprobar", "solicitar_cambios", "rechazar"]
    assert "user_id" not in pausa and "roles" not in pausa
    assert herramientas.llamadas["proponer"][0][1] == "ana"
    assert "metricas" not in herramientas.llamadas


def test_lider_aprueba_promueve_y_sigue_hasta_la_publicacion(tmp_path, herramientas) -> None:
    grafo = construir_grafo(herramientas.dependencias(), checkpointer=InMemorySaver())
    grafo.invoke(_entrada_grafo(tmp_path), config=_cfg(*ANALISTA))

    siguiente = grafo.invoke(_decision("lider1", "aprobar"), config=_cfg(*LIDER))

    assert _pausa(siguiente)["tipo"] == "aprobacion_publicacion"
    assert herramientas.llamadas["promover"] == [
        (Path(herramientas.tmp / "borradores" / "ana" / f"{NOMBRE}-1.1.0").resolve(), "lider1")
    ]
    assert (
        herramientas.llamadas["metricas"][0][0]
        == (herramientas.tmp / "aprobadas" / NOMBRE).resolve()
    )
    # Los nodos con efectos corrieron una sola vez aunque el interrupt se reanudó.
    assert len(herramientas.llamadas["proponer"]) == 1
    assert len(herramientas.llamadas["deck"]) == 1
    assert herramientas.llamadas["bitacora"] == [("aprobacion_skill", "aprobar")]

    # La publicación la aprueba el analista que generó el archivo, no el líder.
    final = grafo.invoke(_decision("ana", "aprobar"), config=_cfg(*ANALISTA))
    assert final["aprobado"] is True
    assert herramientas.llamadas["bitacora"][-1] == ("aprobacion_publicacion", "aprobar")
    assert herramientas.bitacora.verificar()
    assert len(herramientas.bitacora.eventos()) == 2


def test_el_analista_no_puede_aprobar_la_skill(tmp_path, herramientas) -> None:
    grafo = construir_grafo(herramientas.dependencias(), checkpointer=InMemorySaver())
    grafo.invoke(_entrada_grafo(tmp_path), config=_cfg(*ANALISTA))

    resultado = grafo.invoke(_decision("ana", "aprobar"), config=_cfg(*ANALISTA))

    assert resultado["error"]["codigo"] == "E-AUT-001"
    assert "promover" not in herramientas.llamadas


def test_quien_propone_no_aprueba_aunque_sea_lider(tmp_path, herramientas) -> None:
    grafo = construir_grafo(herramientas.dependencias(), checkpointer=InMemorySaver())
    grafo.invoke(_entrada_grafo(tmp_path), config=_cfg(*ANALISTA))

    resultado = grafo.invoke(
        _decision("ana", "aprobar"), config=_cfg("ana", "analista", "lider_riesgo")
    )

    assert resultado["error"]["codigo"] == "E-AUT-004"


def test_aprobador_distinto_de_la_identidad_es_rechazado(tmp_path, herramientas) -> None:
    grafo = construir_grafo(herramientas.dependencias(), checkpointer=InMemorySaver())
    grafo.invoke(_entrada_grafo(tmp_path), config=_cfg(*ANALISTA))

    resultado = grafo.invoke(_decision("otro", "aprobar"), config=_cfg(*LIDER))

    assert resultado["error"]["codigo"] == "E-AUT-003"


@pytest.mark.parametrize(
    ("decision", "descarta"), [("solicitar_cambios", False), ("rechazar", True)]
)
def test_cambios_o_rechazo_terminan_sin_promover(tmp_path, herramientas, decision, descarta):
    grafo = construir_grafo(herramientas.dependencias(), checkpointer=InMemorySaver())
    grafo.invoke(_entrada_grafo(tmp_path), config=_cfg(*ANALISTA))

    final = grafo.invoke(_decision("lider1", decision), config=_cfg(*LIDER))

    assert "__interrupt__" not in final and not final.get("error")
    assert final["decision_skill"]["decision"] == decision
    assert "promover" not in herramientas.llamadas and "metricas" not in herramientas.llamadas
    assert ("descartar" in herramientas.llamadas) is descarta
    assert herramientas.llamadas["bitacora"] == [("aprobacion_skill", decision)]


def test_vencida_solo_la_marca_el_sistema(tmp_path, herramientas) -> None:
    grafo = construir_grafo(herramientas.dependencias(), checkpointer=InMemorySaver())
    grafo.invoke(_entrada_grafo(tmp_path), config=_cfg(*ANALISTA))

    final = grafo.invoke(
        _decision("svc-agente-presentaciones", "vencida"),
        config=_cfg("svc-agente-presentaciones", "sistema"),
    )

    assert final["decision_skill"]["decision"] == "vencida"
    assert "descartar" in herramientas.llamadas


def test_si_fallan_las_pruebas_no_se_pide_aprobacion(tmp_path) -> None:
    herramientas = Herramientas(tmp_path, pruebas_ok=False)
    grafo = construir_grafo(herramientas.dependencias(), checkpointer=InMemorySaver())

    resultado = grafo.invoke(_entrada_grafo(tmp_path), config=_cfg(*ANALISTA))

    assert resultado["error"]["codigo"] == "E-SKL-080"
    assert "__interrupt__" not in resultado
    assert "deck" not in herramientas.llamadas


def test_sin_novedades_sigue_el_flujo_normal(tmp_path) -> None:
    herramientas = Herramientas(tmp_path, novedades=False)
    grafo = construir_grafo(herramientas.dependencias(), checkpointer=InMemorySaver())

    resultado = grafo.invoke(_entrada_grafo(tmp_path), config=_cfg(*ANALISTA))

    assert _pausa(resultado)["tipo"] == "aprobacion_publicacion"
    assert "proponer" not in herramientas.llamadas


def test_otro_analista_no_aprueba_la_publicacion(tmp_path) -> None:
    herramientas = Herramientas(tmp_path, novedades=False)
    grafo = construir_grafo(herramientas.dependencias(), checkpointer=InMemorySaver())
    grafo.invoke(_entrada_grafo(tmp_path), config=_cfg(*ANALISTA))

    resultado = grafo.invoke(_decision("beto", "aprobar"), config=_cfg("beto", "analista"))

    assert resultado["error"]["codigo"] == "E-AUT-003"


def test_bitacora_encadena_y_no_duplica(tmp_path) -> None:
    bitacora = BitacoraJSONL(tmp_path / "b.jsonl")
    evento = {
        "id": "h:skill:x@1.1.0",
        "tipo": "aprobacion_skill",
        "decision": "aprobar",
        "actor": "lider1",
        "agente": "presentaciones",
        "actuando_por": "svc-agente-presentaciones",
    }
    primero = bitacora.registrar(evento)
    assert bitacora.registrar(evento) == primero
    bitacora.registrar({**evento, "id": "h:publicacion", "tipo": "aprobacion_publicacion"})

    assert len(bitacora.eventos()) == 2 and bitacora.verificar()
    texto = (tmp_path / "b.jsonl").read_text(encoding="utf-8").replace("lider1", "otro")
    (tmp_path / "b.jsonl").write_text(texto, encoding="utf-8")
    assert not bitacora.verificar()
    with pytest.raises(BitacoraError):
        bitacora.registrar({"id": "sin-actor", "tipo": "x", "decision": "aprobar"})


CUBO = RAIZ_REPO / "data" / "cortes" / "202609" / "base_cards.parquet"


@pytest.mark.skipif(not CUBO.is_file(), reason="no hay cubo local del corte 202609")
def test_deck_de_ejemplo_real_sin_discrepancias(tmp_path) -> None:
    from basecards.presentaciones.deck_ejemplo import generar_deck_ejemplo

    deck = generar_deck_ejemplo(
        RAIZ_REPO / "skills" / "aprobadas" / NOMBRE,
        tmp_path / "ejemplo.pptx",
        cohorte="202401",
        mob_min=0,
        mob_max=6,
        datos=CUBO,
        corte="202609",
    )

    assert deck["verificacion"]["discrepancias"] == 0, deck["verificacion"]["detalle"]
    assert Path(deck["ruta"]).stat().st_size > 10_000
    assert deck["cifras_clave"]


def test_descartar_aparta_el_borrador(catalogo) -> None:
    borrador = _proponer(catalogo)

    apartado = skill_descartar_borrador(borrador, raiz=catalogo)

    assert not borrador.exists() and apartado.parent.name == ".descartados"
    assert skill_descartar_borrador(borrador, raiz=catalogo) == apartado
    assert all(
        s.origen == "aprobadas"
        for s in skills_listar(catalogo, incluir_borradores=True, user_id="ana")
    )


# ---------------------------------------------------------------------------
# Pedir una skill nueva (skill_derivar)
# ---------------------------------------------------------------------------


def test_derivar_crea_un_borrador_con_nombre_y_formato_nuevos(catalogo) -> None:
    antes = huella(catalogo / "aprobadas")

    borrador = skill_derivar(
        NOMBRE,
        "reporte-trimestral",
        "ana",
        motivo="Reporte trimestral en Word",
        formato="docx",
        raiz=catalogo,
    )

    ruta = Path(borrador.ruta)
    assert huella(catalogo / "aprobadas") == antes
    assert ruta == catalogo / "borradores" / "ana" / "reporte-trimestral-1.0.0"
    assert borrador.validacion["valido"], borrador.validacion["errores"]
    assert skill_formato_principal(ruta) == "docx"
    assert not (ruta / "template.pptx").exists()
    texto = (ruta / "SKILL.md").read_text(encoding="utf-8")
    assert "name: reporte-trimestral" in texto and "docx_ensamblar" in texto
    assert "pptx_ensamblar" not in texto
    assert "# Reporte trimestral" in texto and "## Secciones" in texto
    metadata = json.loads((ruta / "metadata.json").read_text(encoding="utf-8"))
    assert (metadata["name"], metadata["version"], metadata["aprobador"]) == (
        "reporte-trimestral",
        "1.0.0",
        "pendiente",
    )
    assert metadata["salidas"][0] == "docx"
    assert borrador.diff["base"] == NOMBRE and borrador.diff["version_actual"] is None
    assert skill_probar(ruta).ok


def test_derivar_sin_formato_conserva_el_de_la_base(catalogo) -> None:
    borrador = skill_derivar(NOMBRE, "cosechas-bis", "ana", motivo="Variante", raiz=catalogo)
    assert skill_formato_principal(Path(borrador.ruta)) == "pptx"


def test_derivar_rechaza_nombres_tomados_o_repetidos(catalogo) -> None:
    with pytest.raises(SkillError) as tomado:
        skill_derivar(NOMBRE, "rentabilidad", "ana", motivo="x", raiz=catalogo)
    assert tomado.value.codigo == "E-SKL-077"
    skill_derivar(NOMBRE, "nueva-skill", "ana", motivo="x", raiz=catalogo)
    with pytest.raises(SkillError) as repetido:
        skill_derivar(NOMBRE, "nueva-skill", "ana", motivo="x", raiz=catalogo)
    assert repetido.value.codigo == "E-SKL-071"
    with pytest.raises(SkillError):
        skill_derivar(NOMBRE, "Nombre Malo", "ana", motivo="x", raiz=catalogo)
    with pytest.raises(SkillError):
        skill_derivar(NOMBRE, "sin-motivo", "ana", motivo=" ", raiz=catalogo)


def test_la_skill_pedida_se_promueve_con_su_etiqueta(catalogo, repo) -> None:
    borrador = skill_derivar(
        NOMBRE, "reporte-trimestral", "ana", motivo="Reporte", formato="docx", raiz=catalogo
    )

    promocion = skill_promover(Path(borrador.ruta), "lider1", raiz=catalogo)

    assert promocion.etiqueta == "skill/reporte-trimestral@1.0.0"
    assert (catalogo / "aprobadas" / "reporte-trimestral" / "SKILL.md").is_file()
    assert skill_validar(catalogo / "aprobadas" / "reporte-trimestral", raiz=catalogo).valido
    assert _git(repo, "tag", "--list", promocion.etiqueta) == promocion.etiqueta


@pytest.mark.skipif(not CUBO.is_file(), reason="no hay cubo local del corte 202609")
def test_flujo_completo_real_de_una_skill_pedida_en_word(catalogo, repo, tmp_path) -> None:
    """Pedir → pruebas → deck de ejemplo → líder aprueba → promoción → reporte → publicar."""
    from basecards.presentaciones.servicio import Identidad, ServicioPresentaciones
    from tests.presentaciones.test_servicio import EjecutorInmediato

    ana = Identidad("ana", ("analista",), "riesgo")
    lider = Identidad("lider1", ("lider_riesgo",), "riesgo")
    servicio = ServicioPresentaciones(
        raiz=tmp_path / "artefactos",
        raiz_skills_dir=catalogo,
        ejecutor=EjecutorInmediato(),
        registrador_auditoria=lambda evento: evento,
    )

    trabajo = servicio.solicitar_skill(
        ana,
        base=NOMBRE,
        nombre="reporte-comite",
        motivo="Reporte para el comité de riesgo",
        formato="docx",
        cohorte="202401",
        corte="202609",
        mob_min=0,
        mob_max=6,
        redaccion="plantilla",
    )
    pausa = servicio.obtener(lider, trabajo.id)
    assert pausa.estado == "aprobacion_skill", pausa.error
    assert pausa.pendiente["deck_ejemplo"]["ruta"].endswith(".docx")
    assert pausa.pendiente["verificacion"]["discrepancias"] == 0
    assert servicio.archivo(lider, trabajo.id, "ejemplo").suffix == ".docx"

    servicio.decidir(lider, trabajo.id, decision="aprobar")
    revision = servicio.obtener(ana, trabajo.id)
    assert revision.estado == "aprobacion_publicacion", revision.error
    assert revision.verificacion["discrepancias"] == 0
    assert _git(repo, "tag", "--list", "skill/reporte-comite@1.0.0") == "skill/reporte-comite@1.0.0"

    servicio.decidir(ana, trabajo.id, decision="aprobar")
    final = servicio.obtener(ana, trabajo.id)
    assert final.estado == "publicado"
    assert servicio.archivo(ana, trabajo.id, "documento").name == "reporte-comite_202609.docx"
