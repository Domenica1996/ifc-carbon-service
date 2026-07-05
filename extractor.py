"""
Lógica de extracción IFC -> filas planas (elemento, material, cantidades en SI).
Esta es la pieza central del microservicio FastAPI (main.py).
"""
import ifcopenshell
from ifcopenshell.util import unit as ifc_unit
from ifcopenshell.util import element as ifc_element

# Categorías relevantes para huella de carbono estructural/envolvente.
# Se puede ampliar con IfcFurniture, IfcLightFixture, IfcElectricAppliance
# si se quiere cubrir también MEP/mobiliario.
CLASES_RELEVANTES = {
    "IfcWall", "IfcWallStandardCase", "IfcSlab", "IfcColumn", "IfcBeam",
    "IfcMember", "IfcRoof", "IfcCovering", "IfcCurtainWall", "IfcPlate",
    "IfcRailing", "IfcDoor", "IfcWindow", "IfcStair", "IfcStairFlight",
    "IfcRamp", "IfcFooting", "IfcPile", "IfcBuildingElementProxy",
}


def _get_nivel(elemento):
    contenedor = ifc_element.get_container(elemento)
    if contenedor and contenedor.is_a("IfcBuildingStorey"):
        return contenedor.Name
    return None


def _get_categoria_familia_tipo(elemento):
    """Extrae categoría/familia/tipo al estilo Revit desde Pset_*Common o el nombre del tipo."""
    tipo = ifc_element.get_type(elemento)
    familia_tipo = tipo.Name if tipo else None
    categoria = elemento.is_a()
    return categoria, familia_tipo, familia_tipo


def _get_quantities(elemento):
    """Devuelve (volumen_m3, area_m2, longitud_m, unidad_calculo) ya en SI."""
    psets = ifc_element.get_psets(elemento, qtos_only=True)
    vol = area = length = None
    for qto_name, qto in psets.items():
        for key in ("NetVolume", "GrossVolume"):
            if key in qto and vol is None:
                vol = qto[key]
        for key in ("NetSideArea", "GrossSideArea", "NetArea", "GrossArea", "NetFloorArea", "GrossFootprintArea"):
            if key in qto and area is None:
                area = qto[key]
        for key in ("Length", "NetLength"):
            if key in qto and length is None:
                length = qto[key]
    if vol is not None:
        unidad = "volumen"
    elif area is not None:
        unidad = "area"
    elif length is not None:
        unidad = "longitud"
    else:
        unidad = None
    return vol, area, length, unidad


def _material_rows(elemento, vol, area, length):
    """
    Devuelve lista de (nombre_material, fraccion, fraccion_estimada) para el elemento,
    manejando IfcMaterial simple, IfcMaterialConstituentSet e IfcMaterialLayerSetUsage.
    """
    mat = ifc_element.get_material(elemento)
    if mat is None:
        return [("SIN_MATERIAL_ASIGNADO", 1.0, True)]

    if mat.is_a("IfcMaterialConstituentSet"):
        filas = []
        for c in mat.MaterialConstituents:
            nombre = c.Material.Name if c.Material else "<Unnamed>"
            fraccion = c.Fraction if c.Fraction is not None else None
            filas.append((nombre, fraccion, fraccion is None))
        # Si falta alguna fracción, repartir equitativamente como fallback
        if any(f is None for _, f, _ in filas):
            n = len(filas)
            filas = [(nombre, 1.0 / n, True) for nombre, _, _ in filas]
        return filas

    if mat.is_a("IfcMaterialLayerSetUsage"):
        capas = mat.ForLayerSet.MaterialLayers
        espesor_total = sum((c.LayerThickness or 0) for c in capas) or 1.0
        return [
            (c.Material.Name if c.Material else "<Unnamed>", (c.LayerThickness or 0) / espesor_total, False)
            for c in capas
        ]

    if mat.is_a("IfcMaterialList"):
        n = len(mat.Materials)
        return [(m.Name, 1.0 / n, True) for m in mat.Materials]

    # IfcMaterial simple
    nombre = mat.Name if mat.Name else "<Unnamed>"
    return [(nombre, 1.0, False)]


def extraer_elementos(ruta_ifc, incluir_clases=None):
    f = ifcopenshell.open(ruta_ifc)
    escala_long = ifc_unit.calculate_unit_scale(f)  # factor -> metros
    escala_area = escala_long ** 2
    escala_vol = escala_long ** 3

    clases = incluir_clases or CLASES_RELEVANTES
    filas = []
    saltados_sin_qty = 0

    for elemento in f.by_type("IfcProduct"):
        if elemento.is_a() not in clases:
            continue

        vol_raw, area_raw, length_raw, unidad = _get_quantities(elemento)
        if unidad is None:
            saltados_sin_qty += 1
            continue

        vol_m3 = vol_raw * escala_vol if vol_raw is not None else None
        area_m2 = area_raw * escala_area if area_raw is not None else None
        long_m = length_raw * escala_long if length_raw is not None else None

        categoria, familia, tipo = _get_categoria_familia_tipo(elemento)
        nivel = _get_nivel(elemento)

        materiales = _material_rows(elemento, vol_m3, area_m2, long_m)

        for nombre_mat, fraccion, fraccion_estimada in materiales:
            fila = {
                "elemento_id": elemento.GlobalId,
                "ifc_class": elemento.is_a(),
                "categoria_revit": categoria,
                "familia_revit": familia,
                "tipo_elemento": tipo,
                "nivel": nivel,
                "material_ifc": nombre_mat,
                "unidad_calculo": unidad,
                "volumen_m3": round(vol_m3 * fraccion, 6) if vol_m3 is not None else None,
                "area_m2": round(area_m2 * fraccion, 6) if area_m2 is not None else None,
                "longitud_m": round(long_m * fraccion, 6) if long_m is not None else None,
                "fraccion_material": round(fraccion, 4),
                "fraccion_estimada": fraccion_estimada,
                "requiere_revision": nombre_mat in ("<Unnamed>", "SIN_MATERIAL_ASIGNADO"),
            }
            filas.append(fila)

    return {
        "schema_ifc": f.schema,
        "escala_unidad_longitud_a_metros": escala_long,
        "total_elementos_procesados": len(filas),
        "elementos_sin_cantidades_omitidos": saltados_sin_qty,
        "elementos": filas,
    }


if __name__ == "__main__":
    import json
    import sys

    resultado = extraer_elementos(sys.argv[1] if len(sys.argv) > 1 else
                                   "/mnt/user-data/uploads/Snowdon_Towers_Sample_Architectural.ifc")
    print("Schema:", resultado["schema_ifc"])
    print("Escala unidad -> metros:", resultado["escala_unidad_longitud_a_metros"])
    print("Total filas elemento+material:", resultado["total_elementos_procesados"])
    print("Elementos omitidos (sin cantidades):", resultado["elementos_sin_cantidades_omitidos"])
    print("\nMuestra (primeras 5 filas):")
    for fila in resultado["elementos"][:5]:
        print(json.dumps(fila, ensure_ascii=False, indent=2))

    con_revision = sum(1 for e in resultado["elementos"] if e["requiere_revision"])
    print(f"\nFilas que requieren revisión manual (material sin nombre/asignar): {con_revision}")
