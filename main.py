"""
Microservicio de extracción IFC para el pipeline de carbono embebido.
Expone POST /extract: recibe un archivo .ifc y devuelve JSON con
elementos + materiales + cantidades ya convertidas a SI (metros/m2/m3).
"""
import tempfile
import os

from fastapi import FastAPI, UploadFile, File, HTTPException
from extractor import extraer_elementos

app = FastAPI(title="IFC Carbon Extractor", version="1.0")


@app.get("/health")
def health():
    return {"status": "ok"}


@app.post("/extract")
async def extract(file: UploadFile = File(...)):
    if not file.filename.lower().endswith(".ifc"):
        raise HTTPException(status_code=400, detail="El archivo debe tener extensión .ifc")

    with tempfile.NamedTemporaryFile(suffix=".ifc", delete=False) as tmp:
        contenido = await file.read()
        tmp.write(contenido)
        ruta_temporal = tmp.name

    try:
        resultado = extraer_elementos(ruta_temporal)
    except Exception as e:
        raise HTTPException(status_code=422, detail=f"No se pudo procesar el IFC: {e}")
    finally:
        os.unlink(ruta_temporal)

    return resultado
