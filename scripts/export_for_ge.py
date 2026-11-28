"""Write the sample knowledge as .txt files for upload to a Cloud Storage data store.

  python -m scripts.export_for_ge   ->  data/ge_upload/<SOURCE-ID>.txt
"""
from app import config
from app.knowledge.local import load_documents


def main():
    out = config.DATA_DIR / "ge_upload"
    out.mkdir(exist_ok=True)
    for doc in load_documents():
        (out / f"{doc.source_id}.txt").write_text(f"{doc.source_id}: {doc.title}\n\n{doc.text}\n")
        print(out / f"{doc.source_id}.txt")


if __name__ == "__main__":
    main()
