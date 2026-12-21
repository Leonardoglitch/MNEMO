"""Multimodal Embeddings - Suporte para texto, imagem, código e PDF.

Componentes:
- ContentExtractor: Extrai conteúdo de PDFs, código, imagens
- Embedders específicos: CLIP (imagem), CodeBERT (código), LayoutLM (PDF)
- MultimodalEmbedder: Embedder unificado com projection head
- CrossModalIndexer: Indexa e vincula conteúdo cross-modal
"""

from __future__ import annotations

from enum import Enum
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple, Union
import json
import hashlib
import re

import numpy as np

# Imports opcionais (lazy loading)
try:
    import torch  # type: ignore[import-not-found]
    TORCH_AVAILABLE = True
except ImportError:
    TORCH_AVAILABLE = False
    torch = None  # type: ignore[assignment]

try:
    from transformers import AutoModel, AutoTokenizer, AutoImageProcessor  # type: ignore[import-not-found]
    TRANSFORMERS_AVAILABLE = True
except ImportError:
    TRANSFORMERS_AVAILABLE = False

try:
    import pymupdf as fitz  # type: ignore[import-not-found]
    PYMUPDF_AVAILABLE = True
except ImportError:
    PYMUPDF_AVAILABLE = False
    fitz = None  # type: ignore[assignment]

try:
    import pdfplumber  # type: ignore[import-not-found]
    PDFPLUMBER_AVAILABLE = True
except ImportError:
    PDFPLUMBER_AVAILABLE = False
    pdfplumber = None  # type: ignore[assignment]

try:
    from PIL import Image  # type: ignore[import-not-found]
    PIL_AVAILABLE = True
except ImportError:
    PIL_AVAILABLE = False
    Image = None  # type: ignore[assignment]

try:
    import pytesseract  # type: ignore[import-not-found]
    TESSERACT_AVAILABLE = True
except ImportError:
    TESSERACT_AVAILABLE = False
    pytesseract = None  # type: ignore[assignment]


class ModalityType(Enum):
    """Tipos de modalidade suportados."""
    TEXT = "text"
    IMAGE = "image"
    CODE = "code"
    PDF = "pdf"


@dataclass
class ExtractedContent:
    """Conteúdo extraído de um arquivo."""
    modality: ModalityType
    text: str = ""
    metadata: Dict[str, Any] = field(default_factory=dict)  # type: ignore[assignment]
    # Para imagens
    image_path: Optional[str] = None
    # Para código
    language: Optional[str] = None
    ast_data: Optional[Dict] = None
    # Para PDF
    pages: List[Dict] = field(default_factory=list)
    # Embeddings
    embedding: Optional[np.ndarray] = None


@dataclass
class CrossModalLink:
    """Link entre conteúdos de modalidades diferentes."""
    source_id: str
    target_id: str
    link_type: str  # 'contains', 'references', 'illustrates', 'implements'
    confidence: float = 1.0


class ContentExtractor:
    """Extrai conteúdo estruturado de diferentes formatos de arquivo."""
    
    def __init__(self) -> None:
        self._language_extensions = {
            '.py': 'python', '.js': 'javascript', '.ts': 'typescript',
            '.jsx': 'javascript', '.tsx': 'typescript', '.rs': 'rust',
            '.go': 'go', '.java': 'java', '.cpp': 'cpp', '.c': 'c',
            '.cs': 'csharp', '.php': 'php', '.rb': 'ruby', '.swift': 'swift',
            '.kt': 'kotlin', '.scala': 'scala', '.r': 'r', '.m': 'matlab',
            '.sh': 'bash', '.sql': 'sql', '.html': 'html', '.css': 'css',
            '.json': 'json', '.yaml': 'yaml', '.yml': 'yaml', '.xml': 'xml',
            '.md': 'markdown', '.txt': 'text',
        }
    
    def extract(self, path: Union[str, Path]) -> ExtractedContent:
        """Extrai conteúdo baseado na extensão do arquivo."""
        path = Path(path)
        suffix = path.suffix.lower()
        
        if suffix == '.pdf':
            return self.extract_pdf(path)
        elif suffix in {'.png', '.jpg', '.jpeg', '.gif', '.bmp', '.webp', '.tiff'}:
            return self.extract_image(path)
        elif suffix in self._language_extensions:
            return self.extract_code(path)
        elif suffix in {'.txt', '.md', '.rst'}:
            return self.extract_text(path)
        else:
            # Tenta como texto
            return self.extract_text(path)
    
    def extract_pdf(self, path: Path) -> ExtractedContent:
        """Extrai texto, imagens e metadados de PDF."""
        content = ExtractedContent(modality=ModalityType.PDF)
        content.metadata['file_path'] = str(path)
        content.metadata['file_name'] = path.name
        
        if not PYMUPDF_AVAILABLE and not PDFPLUMBER_AVAILABLE:
            content.text = "[PDF extraction not available: install pymupdf or pdfplumber]"
            return content
        
        try:
            if PYMUPDF_AVAILABLE:
                return self._extract_pdf_pymupdf(path, content)
            else:
                return self._extract_pdf_pdfplumber(path, content)
        except Exception as e:
            content.text = f"[Error extracting PDF: {e}]"
            return content
    
    def _extract_pdf_pymupdf(self, path: Path, content: ExtractedContent) -> ExtractedContent:
        doc = fitz.open(path)  # type: ignore[attr-defined]
        content.metadata['page_count'] = len(doc)
        content.metadata['metadata'] = doc.metadata
        
        all_text = []
        images = []
        
        for page_num in range(len(doc)):
            page = doc[page_num]  # type: ignore[index]
            text = page.get_text()  # type: ignore[attr-defined]
            all_text.append(text)
            
            # Extrai imagens da página
            image_list = page.get_images(full=True)  # type: ignore[attr-defined]
            page_images = []
            for img_index, img in enumerate(image_list):
                xref = img[0]  # type: ignore[index]
                pix = fitz.Pixmap(doc, xref)  # type: ignore[attr-defined]
                if pix.n < 5:  # GRAY ou RGB  # type: ignore[attr-defined]
                    img_data = pix.tobytes("png")  # type: ignore[attr-defined]
                else:  # CMYK
                    pix = fitz.Pixmap(fitz.csRGB, pix)  # type: ignore[attr-defined]
                    img_data = pix.tobytes("png")  # type: ignore[attr-defined]
                
                # Hash da imagem para deduplicação
                img_hash = hashlib.md5(img_data).hexdigest()[:16]
                img_info: Dict[str, Any] = {
                    'page': page_num,
                    'index': img_index,
                    'hash': img_hash,
                    'width': pix.width,
                    'height': pix.height,
                    'data': img_data  # Em produção, salvar em arquivo
                }
                page_images.append(img_info)
            
            content.pages.append({  # type: ignore[dict-item]
                'page': page_num,
                'text': text,
                'images': page_images,
                'char_count': len(text)
            })
            all_text.append(text)
            images.extend(page_images)
        
        content.text = "\n\n".join(all_text)
        content.metadata['images'] = images  # type: ignore[assignment]
        content.metadata['total_images'] = len(images)  # type: ignore[assignment]
        doc.close()  # type: ignore[attr-defined]
        return content
    
    def _extract_pdf_pdfplumber(self, path: Path, content: ExtractedContent) -> ExtractedContent:
        all_text = []
        with pdfplumber.open(path) as pdf:
            content.metadata['page_count'] = len(pdf.pages)
            content.metadata['metadata'] = pdf.metadata
            
            for page_num, page in enumerate(pdf.pages):
                text = page.extract_text() or ""
                content.pages.append({  # type: ignore[dict-item]
                    'page': page_num,
                    'text': text,
                    'char_count': len(text)
                })
                all_text.append(text)
        
        content.text = "\n\n".join(all_text)
        return content
    
    def extract_image(self, path: Path) -> ExtractedContent:
        """Extrai metadados e OCR de imagem."""
        content = ExtractedContent(modality=ModalityType.IMAGE)
        content.image_path = str(path)
        content.metadata['file_path'] = str(path)
        content.metadata['file_name'] = path.name
        
        if not PIL_AVAILABLE:
            content.text = "[Image processing not available: install pillow]"
            return content
        
        try:
            img = Image.open(path)
            content.metadata['width'] = img.width
            content.metadata['height'] = img.height
            content.metadata['format'] = img.format
            content.metadata['mode'] = img.mode
            
            # OCR se disponível
            if TESSERACT_AVAILABLE:
                try:
                    text = pytesseract.image_to_string(img, lang='por+eng')
                    content.text = text.strip()
                    content.metadata['ocr_confidence'] = 'high' if len(text.strip()) > 10 else 'low'
                except Exception:
                    content.text = "[OCR failed]"
            else:
                content.text = "[OCR not available: install tesseract]"
            
            # Se não há texto via OCR, usa nome do arquivo
            if not content.text or content.text.startswith("["):
                content.text = f"Image: {path.name}"
                
        except Exception as e:
            content.text = f"[Error processing image: {e}]"
        
        return content
    
    def extract_code(self, path: Path) -> ExtractedContent:
        """Extrai código com metadados de linguagem."""
        content = ExtractedContent(modality=ModalityType.CODE)
        content.metadata['file_path'] = str(path)
        content.metadata['file_name'] = path.name
        
        try:
            text = path.read_text(encoding='utf-8')
            content.text = text
            content.metadata['char_count'] = len(text)
            content.metadata['line_count'] = len(text.splitlines())
            
            # Detecta linguagem
            suffix = path.suffix.lower()
            content.language = self._language_extensions.get(suffix, 'text')
            content.metadata['language'] = content.language
            
            # Extrai imports/funções/classes (heurística simples)
            content.metadata['imports'] = self._extract_imports(text, content.language)
            content.metadata['functions'] = self._extract_functions(text, content.language)
            content.metadata['classes'] = self._extract_classes(text, content.language)
            
        except Exception as e:
            content.text = f"[Error reading code: {e}]"
        
        return content
    
    def extract_text(self, path: Path) -> ExtractedContent:
        """Extrai texto simples."""
        content = ExtractedContent(modality=ModalityType.TEXT)
        content.metadata['file_path'] = str(path)
        content.metadata['file_name'] = path.name
        
        try:
            content.text = path.read_text(encoding='utf-8')
            content.metadata['char_count'] = len(content.text)
            content.metadata['line_count'] = len(content.text.splitlines())
        except Exception as e:
            content.text = f"[Error reading text: {e}]"
        
        return content
    
    def _extract_imports(self, text: str, language: str) -> List[str]:
        """Extrai imports do código (heurística)."""
        imports = []
        if language == 'python':
            for line in text.splitlines():
                line = line.strip()
                if line.startswith('import ') or line.startswith('from '):
                    imports.append(line)
        elif language in {'javascript', 'typescript'}:
            for line in text.splitlines():
                line = line.strip()
                if line.startswith('import ') or line.startswith('require('):
                    imports.append(line)
        return imports[:50]  # Limita
    
    def _extract_functions(self, text: str, language: str) -> List[str]:
        """Extrai nomes de funções (heurística)."""
        functions = []
        if language == 'python':
            for line in text.splitlines():
                line = line.strip()
                if line.startswith('def ') or line.startswith('async def '):
                    func_name = line.split('(')[0].replace('def ', '').replace('async ', '').strip()
                    functions.append(func_name)
        return functions[:50]
    
    def _extract_classes(self, text: str, language: str) -> List[str]:
        """Extrai nomes de classes (heurística)."""
        classes = []
        if language == 'python':
            for line in text.splitlines():
                line = line.strip()
                if line.startswith('class '):
                    class_name = line.split('(')[0].replace('class ', '').split(':')[0].strip()
                    classes.append(class_name)
        return classes[:20]


class CLIPImageEmbedder:
    """Embedder para imagens usando CLIP."""
    
    def __init__(self, model_name: str = "openai/clip-vit-base-patch32"):
        self.model_name = model_name
        self.model = None
        self.processor = None
        self._device = "cuda" if TORCH_AVAILABLE and torch.cuda.is_available() else "cpu"
    
    def _load_model(self) -> None:
        if not TRANSFORMERS_AVAILABLE:
            raise RuntimeError("transformers not available")
        if self.model is None:
            from transformers import CLIPModel, CLIPProcessor
            self.model = CLIPModel.from_pretrained(self.model_name).to(self._device)
            self.processor = CLIPProcessor.from_pretrained(self.model_name)
            self.model.eval()
    
    def embed(self, image_path: Union[str, Path]) -> np.ndarray:
        """Gera embedding para imagem."""
        if not PIL_AVAILABLE:
            raise RuntimeError("PIL not available")
        
        self._load_model()
        image = Image.open(image_path).convert("RGB")
        inputs = self.processor(images=image, return_tensors="pt").to(self._device)
        
        with torch.no_grad():
            image_features = self.model.get_image_features(**inputs)
            # Normaliza
            image_features = image_features / image_features.norm(dim=-1, keepdim=True)
        
        return image_features.cpu().numpy().astype(np.float32)  # type: ignore[return-value].flatten()  # type: ignore[return-value]
    
    def embed_batch(self, image_paths: List[Union[str, Path]]) -> np.ndarray:
        """Embeddings em lote."""
        self._load_model()
        images = [Image.open(p).convert("RGB") for p in image_paths]
        inputs = self.processor(images=images, return_tensors="pt", padding=True).to(self._device)
        
        with torch.no_grad():
            image_features = self.model.get_image_features(**inputs)
            image_features = image_features / image_features.norm(dim=-1, keepdim=True)
        
        return image_features.cpu().numpy().astype(np.float32)  # type: ignore[return-value]


class CodeBERTEmbedder:
    """Embedder para código usando CodeBERT."""
    
    def __init__(self, model_name: str = "microsoft/codebert-base"):
        self.model_name = model_name
        self.model = None
        self.tokenizer = None
        self._device = "cuda" if TORCH_AVAILABLE and torch.cuda.is_available() else "cpu"
    
    def _load_model(self) -> None:
        if not TRANSFORMERS_AVAILABLE:
            raise RuntimeError("transformers not available")
        if self.model is None:
            self.tokenizer = AutoTokenizer.from_pretrained(self.model_name)
            self.model = AutoModel.from_pretrained(self.model_name).to(self._device)
            self.model.eval()
    
    def embed(self, code: str) -> np.ndarray:
        """Gera embedding para código."""
        self._load_model()
        inputs = self.tokenizer(code, return_tensors="pt", truncation=True, max_length=512).to(self._device)
        
        with torch.no_grad():
            outputs = self.model(**inputs)
            # Usa [CLS] token
            embedding = outputs.last_hidden_state[:, 0, :]
            embedding = embedding / embedding.norm(dim=-1, keepdim=True)
        
        return embedding.cpu().numpy().astype(np.float32)  # type: ignore[return-value].flatten()  # type: ignore[return-value]
    
    def embed_batch(self, codes: List[str]) -> np.ndarray:
        self._load_model()
        inputs = self.tokenizer(codes, return_tensors="pt", truncation=True, max_length=512, padding=True).to(self._device)
        
        with torch.no_grad():
            outputs = self.model(**inputs)
            embeddings = outputs.last_hidden_state[:, 0, :]
            embeddings = embeddings / embeddings.norm(dim=-1, keepdim=True)
        
        return embeddings.cpu().numpy().astype(np.float32)


class LayoutLMEmbedder:
    """Embedder para PDFs usando LayoutLMv3."""
    
    def __init__(self, model_name: str = "microsoft/layoutlmv3-base"):
        self.model_name = model_name
        self.model = None
        self.processor = None
        self._device = "cuda" if TORCH_AVAILABLE and torch.cuda.is_available() else "cpu"
    
    def _load_model(self) -> None:
        if not TRANSFORMERS_AVAILABLE:
            raise RuntimeError("transformers not available")
        if self.model is None:
            from transformers import LayoutLMv3Model, LayoutLMv3Processor
            self.processor = LayoutLMv3Processor.from_pretrained(self.model_name, apply_ocr=False)
            self.model = LayoutLMv3Model.from_pretrained(self.model_name).to(self._device)
            self.model.eval()
    
    def embed(self, pdf_path: Union[str, Path], extracted_content: ExtractedContent) -> np.ndarray:
        """Gera embedding para PDF usando LayoutLMv3."""
        if not PYMUPDF_AVAILABLE:
            raise RuntimeError("PyMuPDF not available")
        
        self._load_model()
        
        # Usa primeira página como representação (ou concatena)
        doc = fitz.open(pdf_path)
        if len(doc) == 0:
            doc.close()  # type: ignore[attr-defined]
            return np.zeros(768, dtype=np.float32)
        
        page = doc[0]
        pix = page.get_pixmap(dpi=224)  # LayoutLMv3 usa 224x224
        img = Image.frombytes("RGB", [pix.width, pix.height], pix.samples)
        doc.close()  # type: ignore[attr-defined]
        
        text = extracted_content.text[:1000]  # Limita texto
        inputs = self.processor(images=img, text=text, return_tensors="pt", truncation=True, max_length=512).to(self._device)
        
        with torch.no_grad():
            outputs = self.model(**inputs)
            embedding = outputs.last_hidden_state[:, 0, :]  # [CLS]
            embedding = embedding / embedding.norm(dim=-1, keepdim=True)
        
        return embedding.cpu().numpy().astype(np.float32)  # type: ignore[return-value].flatten()  # type: ignore[return-value]


class ProjectionHead:
    """Projection head para alinhar espaços latentes multimodais."""
    
    def __init__(self, input_dim: int = 768, hidden_dim: int = 1024, output_dim: int = 768) -> None:
        self.input_dim = input_dim
        self.output_dim = output_dim
        
        if TORCH_AVAILABLE:
            import torch  # type: ignore[import-not-found]
            import torch.nn as nn  # type: ignore[import-not-found]
            self.model = nn.Sequential(
                nn.Linear(input_dim, hidden_dim),
                nn.GELU(),
                nn.LayerNorm(hidden_dim),
                nn.Linear(hidden_dim, output_dim),
                nn.LayerNorm(output_dim)
            ).to("cuda" if torch.cuda.is_available() else "cpu")
            self.model.eval()
        else:
            self.model = None
    
    def project(self, embedding: np.ndarray) -> np.ndarray:
        """Projeta embedding para espaço unificado."""
        if self.model is None:
            # Fallback: truncation/padding simples
            if len(embedding) > self.output_dim:
                return embedding[:self.output_dim]
            elif len(embedding) < self.output_dim:
                return np.pad(embedding, (0, self.output_dim - len(embedding)))
            return embedding
        
        with torch.no_grad():
            tensor = torch.from_numpy(embedding).unsqueeze(0).float()
            if torch.cuda.is_available():
                tensor = tensor.cuda()
            projected = self.model(tensor)
            return projected.cpu().numpy().flatten().astype(np.float32)  # type: ignore[return-value]


class MultimodalEmbedder:
    """Embedder unificado para múltiplas modalidades."""
    
    def __init__(self, projection_dim: int = 768) -> None:
        self.projection_dim = projection_dim
        self.text_embedder = None  # Será injetado
        self.image_embedder = CLIPImageEmbedder()
        self.code_embedder = CodeBERTEmbedder()
        self.pdf_embedder = LayoutLMEmbedder()
        self.projection_head = ProjectionHead(output_dim=projection_dim)
        self.extractor = ContentExtractor()
    
    def set_text_embedder(self, embedder: Any) -> None:
        """Injeta embedder de texto (ex: NvidiaEmbeddings)."""
        self.text_embedder = embedder
    
    def embed(self, content: ExtractedContent) -> np.ndarray:
        """Gera embedding unificado para conteúdo extraído."""
        raw_embedding = None
        
        if content.modality == ModalityType.TEXT:
            if self.text_embedder:
                raw = self.text_embedder.embed([content.text])[0]
                raw_embedding = np.array(raw, dtype=np.float32)
        elif content.modality == ModalityType.IMAGE:
            if content.image_path:
                raw_embedding = self.image_embedder.embed(content.image_path)
        elif content.modality == ModalityType.CODE:
            raw_embedding = self.code_embedder.embed(content.text)
        elif content.modality == ModalityType.PDF:
            raw_embedding = self.pdf_embedder.embed(content.image_path or "", content)
        
        if raw_embedding is not None:
            # Projeta para espaço unificado
            return self.projection_head.project(raw_embedding)
        
        # Fallback
        return np.zeros(self.projection_dim, dtype=np.float32)


class CrossModalIndexer:
    """Indexa e vincula conteúdo cross-modal."""
    
    def __init__(self, embedder: MultimodalEmbedder) -> None:
        self.embedder = embedder
        self.extractor = ContentExtractor()
    
    def index_file(self, path: Union[str, Path]) -> Tuple[ExtractedContent, List[CrossModalLink]]:
        """Indexa arquivo e retorna conteúdo + links cross-modal."""
        path = Path(path)
        content = self.extractor.extract(path)
        
        # Gera embedding
        content.embedding = self.embedder.embed(content)
        
        # Detecta links cross-modal (heurísticas)
        links = self._detect_cross_modal_links(content)
        
        return content, links
    
    def _detect_cross_modal_links(self, content: ExtractedContent) -> List[CrossModalLink]:
        """Detecta links entre modalidades (heurísticas)."""
        links = []
        
        if content.modality == ModalityType.PDF:
            # PDF pode conter código e imagens
            if content.metadata.get('total_images', 0) > 0:
                links.append(CrossModalLink(
                    source_id=content.metadata.get('file_path', ''),
                    target_id='images',
                    link_type='contains',
                    confidence=0.9
                ))
            
            # Procura por código no texto do PDF
            code_indicators = ['def ', 'class ', 'function ', 'import ', 'const ', 'let ', 'var ']
            text_lower = content.text.lower()
            if any(ind in text_lower for ind in code_indicators):
                links.append(CrossModalLink(
                    source_id=content.metadata.get('file_path', ''),
                    target_id='code',
                    link_type='contains',
                    confidence=0.7
                ))
        
        elif content.modality == ModalityType.CODE:
            # Código pode referenciar documentação
            imports = content.metadata.get('imports', [])
            for imp in imports:
                if any(kw in imp.lower() for kw in ['doc', 'readme', 'guide', 'tutorial']):
                    links.append(CrossModalLink(
                        source_id=content.metadata.get('file_path', ''),
                        target_id='documentation',
                        link_type='references',
                        confidence=0.6
                    ))
                    break
        
        return links


# Funções utilitárias
def get_supported_modalities() -> List[str]:
    """Retorna modalidades suportadas baseado em dependências disponíveis."""
    modalities = [ModalityType.TEXT.value]
    if PIL_AVAILABLE:
        modalities.append(ModalityType.IMAGE.value)
    if TRANSFORMERS_AVAILABLE and TORCH_AVAILABLE:
        modalities.extend([ModalityType.CODE.value, ModalityType.PDF.value])
    return modalities


def is_multimodal_available() -> bool:
    """Verifica se suporte multimodal está disponível."""
    return PIL_AVAILABLE or (TRANSFORMERS_AVAILABLE and TORCH_AVAILABLE)


# Instâncias globais (lazy)
_multimodal_embedder: Optional[MultimodalEmbedder] = None
_cross_modal_indexer: Optional[CrossModalIndexer] = None

def get_multimodal_embedder(projection_dim: int = 768) -> MultimodalEmbedder:
    global _multimodal_embedder
    if _multimodal_embedder is None:
        _multimodal_embedder = MultimodalEmbedder(projection_dim=projection_dim)
    return _multimodal_embedder

def get_cross_modal_indexer() -> CrossModalIndexer:
    global _cross_modal_indexer
    if _cross_modal_indexer is None:
        _cross_modal_indexer = CrossModalIndexer(get_multimodal_embedder())
    return _cross_modal_indexer

def reset_multimodal() -> None:
    global _multimodal_embedder, _cross_modal_indexer
    _multimodal_embedder = None
    _cross_modal_indexer = None