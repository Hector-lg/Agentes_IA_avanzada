"""Propuesta de skills (RB-07, RB-08): novedades del paquete, borrador, validación y versión.

Cada prueba trabaja sobre una copia del catálogo en un directorio temporal: nunca toca
``skills/`` del repositorio.
"""

from __future__ import annotations

import hashlib
import json
import shutil
import subprocess
from pathlib import Path

import pytest

from basecards.herramientas.paquete import paquete_validar
from basecards.herramientas.skills import (
    GitVersionador,
    SkillError,
    clasificar_cambio,
    etiqueta_skill,
    siguiente_version,
    skill_mas_parecida,
    skill_probar,
    skill_promover,
    skill_proponer_borrador,
    skill_revertir,
    skill_validar,
    skills_listar,
)

RAIZ_REPO = Path(__file__).resolve().parents[2]
NOMBRE = "seguimiento-cosechas"


def huella(carpeta: Path) -> str:
    """sha256 de todos los archivos de una carpeta, para probar que no cambió."""
    digest = hashlib.sha256()
    for archivo in sorted(
        p for p in carpeta.rglob("*") if p.is_file() and "__pycache__" not in p.parts
    ):
        digest.update(archivo.relative_to(carpeta).as_posix().encode())
        digest.update(archivo.read_bytes())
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
