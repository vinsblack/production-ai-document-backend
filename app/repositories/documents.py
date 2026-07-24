import uuid

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.document import Document


class DocumentRepository:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def get(self, document_id: uuid.UUID) -> Document | None:
        return await self.session.get(Document, document_id)

    async def get_by_sha256(self, sha256: str) -> Document | None:
        return await self.session.scalar(select(Document).where(Document.sha256 == sha256))

    async def list(self, offset: int, limit: int) -> tuple[list[Document], int]:
        items = list(
            (await self.session.scalars(
                select(Document).order_by(Document.created_at.desc()).offset(offset).limit(limit)
            )).all()
        )
        total = await self.session.scalar(select(func.count()).select_from(Document))
        return items, total or 0

    async def add(self, document: Document) -> Document:
        self.session.add(document)
        await self.session.flush()
        return document

    async def commit(self) -> None:
        await self.session.commit()

