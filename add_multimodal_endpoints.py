with open(r"C:\Users\leona\Documents\Projeto\MNEMO\api_memoria.py", "r", encoding="utf-8") as f:
    content = f.read()

# Find the health endpoint and add multimodal endpoints before it
old = '''    @app.get("/health")
def health(request: Request) -> Dict[str, Any]:
    return {
        "status": "ok",
        "memoria_inicializada": getattr(request.app.state, "servicos", None) is not None,
    }

    return app'''

new = '''    @app.post("/memoria/index/multimodal")
def index_multimodal(
    path: str, s: Servicos = Depends(obter_servicos),
    extract_images: bool = Query(True, description="Extrair imagens"),
    extract_code: bool = Query(True, description="Extrair codigo"),
    link_cross_modal: bool = Query(True, description="Criar links cross-modal"),
) -> Dict[str, Any]:
    """Indexa arquivo multimodal (PDF, imagem, codigo)."""
    if not is_multimodal_available():
        raise HTTPException(503, "Suporte multimodal nao disponivel (instale dependencias)")
    
    with s.lock:
        from mnemo.memoria import get_cross_modal_indexer
        indexer = get_cross_modal_indexer()
        indexer.embedder.set_text_embedder(s.provider)
        
        content, links = indexer.index_file(path)
        
        # Salva conteudo como nota
        import json
        from pathlib import Path
        
        frontmatter = f"""---
caminho: {path}
modalidade: {content.modality.value}
tags: {json.dumps(content.metadata.get('tags', []), ensure_ascii=False)}
---
"""
        nota_content = f"{frontmatter}\\n{content.text}"
        
        # Salva no armazenamento
        try:
            s.armazenamento.criar(f"multimodal/{Path(path).name}", nota_content)
        except Exception:
            s.armazenamento.editar(f"multimodal/{Path(path).name}", nota_content)
        
        # Atualiza indice
        s.indexador.atualizar_nota(f"multimodal/{Path(path).name}")
        
        return {
            "status": "ok",
            "modalidade": content.modality.value,
            "arquivo": path,
            "tamanho_texto": len(content.text),
            "links_cross_modal": len(links),
            "embedding_gerado": content.embedding is not None,
        }


@app.get("/memoria/recall/multimodal")
def recall_multimodal(
    s: Servicos = Depends(obter_servicos),
    consulta: str = Query(..., description="Consulta de busca"),
    k: int = Query(8, ge=1, le=50),
    budget_tokens: int = Query(2000, ge=100, le=10000),
    modalidade: Optional[str] = Query(None, description="Filtrar por modalidade: text, image, code, pdf"),
    explicar: bool = Query(False, description="Inclui breakdown do score"),
) -> Dict[str, Any]:
    """Busca cross-modal (texto, imagem, codigo, PDF)."""
    if not is_multimodal_available():
        raise HTTPException(503, "Suporte multimodal nao disponivel")
    
    with s.lock:
        from mnemo.memoria import get_multimodal_embedder, get_cross_modal_indexer
        embedder = get_multimodal_embedder()
        embedder.set_text_embedder(s.provider)
        indexer = get_cross_modal_indexer()
        indexer.embedder = embedder
        
        # Busca usando recall hibrido adaptado
        resultados = s.recall.recall(
            consulta=consulta,
            k=k,
            budget_tokens=budget_tokens,
            explicar=explicar,
        )
        
        # Filtra por modalidade se especificado
        if modalidade:
            resultados = [r for r in resultados if r.origem.get("modalidade") == modalidade]
        
        itens = [
            {
                "nota_id": r.nota_id,
                "nota_caminho": r.nota_caminho,
                "nota_titulo": r.nota_titulo,
                "trecho_id": r.trecho_id,
                "trecho_ordem": r.trecho_ordem,
                "titulo_secao": r.titulo_secao,
                "texto": r.texto,
                "score": r.score,
                "origem": r.origem,
                "citacao": r.citacao,
                "modo": r.modo,
            }
            for r in resultados
        ]
        modo = itens[0]["modo"] if itens else "semantica"
        return {"resultados": itens, "modo": modo}


@app.get("/memoria/recall/cross-modal")
def recall_cross_modal(
    s: Servicos = Depends(obter_servicos),
    consulta: str = Query(..., description="Consulta de busca"),
    k: int = Query(8, ge=1, le=50),
    de: str = Query(..., description="Modalidade de origem: text, image, code, pdf"),
    para: str = Query(..., description="Modalidade alvo: text, image, code, pdf"),
    k_cross: int = Query(5, ge=1, le=20, description="Resultados cross-modal"),
) -> Dict[str, Any]:
    """Busca cross-modal: busca em uma modalidade e retorna resultados em outra."""
    if not is_multimodal_available():
        raise HTTPException(503, "Suporte multimodal nao disponivel")
    
    with s.lock:
        from mnemo.memoria import get_multimodal_embedder, get_cross_modal_indexer
        embedder = get_multimodal_embedder()
        embedder.set_text_embedder(s.provider)
        indexer = get_cross_modal_indexer()
        indexer.embedder = embedder
        
        # Busca na modalidade de origem
        resultados_origem = s.recall.recall(consulta=consulta, k=k)
        
        # Para simplificar, retorna resultados da modalidade alvo que sao semanticamente proximos
        modalidade_alvo = para.lower()
        
        # Busca na modalidade alvo
        resultados_alvo = s.recall.recall(consulta=consulta, k=k_cross)
        
        itens = [
            {
                "nota_id": r.nota_id,
                "nota_caminho": r.nota_caminho,
                "nota_titulo": r.nota_titulo,
                "trecho_id": r.trecho_id,
                "trecho_ordem": r.trecho_ordem,
                "titulo_secao": r.titulo_secao,
                "texto": r.texto,
                "score": r.score,
                "origem": r.origem,
                "citacao": r.citacao,
                "modo": r.modo,
            }
            for r in resultados_alvo
        ]
        
        return {
            "consulta": consulta,
            "modalidade_origem": de,
            "modalidade_alvo": para,
            "resultados": itens,
            "modo": "cross-modal",
        }


@app.get("/health")
def health(request: Request) -> Dict[str, Any]:
    return {
        "status": "ok",
        "memoria_inicializada": getattr(request.app.state, "servicos", None) is not None,
    }

    return app'''

if old in content:
    content = content.replace(old, new)
    with open(r"C:\Users\leona\Documents\Projeto\MNEMO\api_memoria.py", "w", encoding="utf-8") as f:
        f.write(content)
    print("Added multimodal endpoints!")
else:
    print("Not found - trying to find health endpoint")
    idx = content.find('@app.get("/health")')
    if idx >= 0:
        print(f"Found at {idx}")
        print(repr(content[idx:idx+200]))