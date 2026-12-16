"""Bounded text extraction from modern Microsoft Office files."""
from __future__ import annotations
import io, os, zipfile
from typing import Any
MAX_ARCHIVE_MEMBERS=5000
MAX_UNCOMPRESSED_BYTES=50*1024*1024
MAX_MEMBER_BYTES=20*1024*1024
MAX_COMPRESSION_RATIO=100
SUPPORTED_EXTENSIONS={".docx",".xlsx",".xlsm",".pptx"}
class OfficeDocumentError(ValueError):
    """A supported Office document could not be safely extracted."""
def _validate_archive(payload: bytes) -> None:
    try:
        with zipfile.ZipFile(io.BytesIO(payload)) as archive:
            infos=archive.infolist()
            if len(infos)>MAX_ARCHIVE_MEMBERS: raise OfficeDocumentError("Office document contains too many internal files.")
            total=0
            for info in infos:
                if info.file_size>MAX_MEMBER_BYTES: raise OfficeDocumentError("An Office document component exceeds the extraction limit.")
                total+=info.file_size
                if total>MAX_UNCOMPRESSED_BYTES: raise OfficeDocumentError("Office document expands beyond the extraction limit.")
                if info.file_size and info.compress_size==0: raise OfficeDocumentError("Office document contains an invalid compressed component.")
                if info.compress_size and info.file_size/info.compress_size>MAX_COMPRESSION_RATIO: raise OfficeDocumentError("Office document has an unsafe compression ratio.")
    except zipfile.BadZipFile as error: raise OfficeDocumentError("The file is not a valid modern Office document.") from error
def _append(lines: list[str], value: Any, remaining: int) -> int:
    text=str(value).strip() if value is not None else ""
    if not text or remaining<=0: return remaining
    lines.append(text[:remaining])
    return remaining-min(len(text),remaining)
def extract_office_document(filename: str,payload: bytes,max_chars: int=12000)->dict[str,Any]:
    if not isinstance(filename,str) or not filename.strip(): raise OfficeDocumentError("A filename is required.")
    ext=os.path.splitext(filename)[1].casefold()
    if ext not in SUPPORTED_EXTENSIONS: raise OfficeDocumentError("Supported formats are DOCX, XLSX, XLSM, and PPTX.")
    if not isinstance(payload,bytes) or not payload: raise OfficeDocumentError("The Office file is empty or invalid.")
    if len(payload)>12*1024*1024: raise OfficeDocumentError("Office files are limited to 12 MB.")
    if not 1000<=max_chars<=20000: raise OfficeDocumentError("max_chars must be between 1,000 and 20,000.")
    _validate_archive(payload)
    lines=[]; remaining=max_chars
    metadata={"filename":os.path.basename(filename),"format":ext[1:]}
    try:
        if ext==".docx":
            from docx import Document
            doc=Document(io.BytesIO(payload))
            metadata.update(paragraph_count=len(doc.paragraphs),table_count=len(doc.tables))
            for i,p in enumerate(doc.paragraphs,1):
                if remaining<=0: break
                if p.text.strip():
                    style=p.style.name if p.style else ""
                    remaining=_append(lines,f"[Paragraph {i}{'; '+style if style else ''}] {p.text}",remaining)
            for ti,table in enumerate(doc.tables,1):
                if remaining<=0: break
                remaining=_append(lines,f"[Table {ti}]",remaining)
                for ri,row in enumerate(table.rows,1):
                    if remaining<=0: break
                    remaining=_append(lines,f"Row {ri}: "+" | ".join(" ".join(c.text.split()) for c in row.cells),remaining)
            for si,section in enumerate(doc.sections,1):
                for label,part in (("Header",section.header),("Footer",section.footer)):
                    value=" ".join(p.text.strip() for p in part.paragraphs if p.text.strip())
                    if value and remaining>0: remaining=_append(lines,f"[{label} {si}] {value}",remaining)
        elif ext in {".xlsx",".xlsm"}:
            from openpyxl import load_workbook
            book=load_workbook(io.BytesIO(payload),read_only=True,data_only=False,keep_links=False)
            metadata["sheet_count"]=len(book.worksheets); cells=0
            for sheet_index, sheet in enumerate(book.worksheets):
                if sheet_index >= 50:
                    break
                if remaining<=0 or cells>=10000: break
                remaining=_append(lines,f"[Sheet: {sheet.title}; state={sheet.sheet_state}]",remaining)
                for row_index, row in enumerate(sheet.iter_rows(), 1):
                    if row_index > 1000:
                        break
                    if remaining<=0 or cells>=10000: break
                    values=[f"{c.coordinate}={c.value}" for c in row[:50] if c.value is not None]
                    cells+=len(values)
                    if values: remaining=_append(lines," | ".join(values),remaining)
            book.close(); metadata["cells_included"]=cells
            metadata["formula_note"]="Formulas are shown as formulas; Alice does not recalculate workbook formulas."
        else:
            from pptx import Presentation
            deck=Presentation(io.BytesIO(payload)); metadata["slide_count"]=len(deck.slides)
            for sn,slide in enumerate(deck.slides,1):
                if remaining<=0: break
                remaining=_append(lines,f"[Slide {sn}]",remaining)
                for shape in slide.shapes:
                    if remaining<=0: break
                    if getattr(shape,"has_text_frame",False):
                        value="\n".join(p.text for p in shape.text_frame.paragraphs).strip()
                        if value: remaining=_append(lines,value,remaining)
                    if getattr(shape,"has_table",False):
                        for row in shape.table.rows:
                            if remaining<=0: break
                            remaining=_append(lines," | ".join(c.text.strip() for c in row.cells),remaining)
                if getattr(slide,"has_notes_slide",False):
                    notes=slide.notes_slide.notes_text_frame.text.strip()
                    if notes and remaining>0: remaining=_append(lines,f"[Speaker notes] {notes}",remaining)
    except OfficeDocumentError: raise
    except ImportError as error:
        package={".docx":"python-docx",".xlsx":"openpyxl",".xlsm":"openpyxl",".pptx":"python-pptx"}[ext]
        raise OfficeDocumentError(f"Office reader dependency is missing ({package}). Install Alice's optional 'documents' dependencies.") from error
    except Exception as error: raise OfficeDocumentError(f"Could not extract this {ext[1:].upper()} document ({type(error).__name__}).") from error
    extracted="\n".join(lines).strip()
    if not extracted: raise OfficeDocumentError("No extractable text was found. The document may contain only images or unsupported embedded content.")
    return {"status":"success",**metadata,"text":extracted,"truncated":remaining<=0,"characters":len(extracted),"limitations":["Text extraction only; embedded images and scanned content are not OCR-processed.","Complex layout, comments, tracked changes, macros, and some embedded objects may not be represented."]}
