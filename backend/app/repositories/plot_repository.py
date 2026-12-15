import uuid

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models.khasra import KhasraPlot


class PlotRepository:
    def __init__(self, session: Session) -> None:
        self._s = session

    def get(self, plot_id: uuid.UUID, *, for_update: bool = False) -> KhasraPlot | None:
        stmt = select(KhasraPlot).where(KhasraPlot.id == plot_id)
        if for_update:
            stmt = stmt.with_for_update().execution_options(populate_existing=True)
        return self._s.scalar(stmt)

    def list_for_version(self, version_id: uuid.UUID) -> list[KhasraPlot]:
        return list(
            self._s.scalars(
                select(KhasraPlot)
                .where(KhasraPlot.map_version_id == version_id)
                .order_by(KhasraPlot.khasra_number_normalized, KhasraPlot.id)
            )
        )

    def get_many(self, version_id: uuid.UUID, plot_ids: list[uuid.UUID]) -> list[KhasraPlot]:
        return list(
            self._s.scalars(
                select(KhasraPlot)
                .where(KhasraPlot.map_version_id == version_id, KhasraPlot.id.in_(plot_ids))
                .with_for_update()
                .execution_options(populate_existing=True)
            )
        )

    def count_for_version(self, version_id: uuid.UUID) -> int:
        return (
            self._s.scalar(
                select(func.count())
                .select_from(KhasraPlot)
                .where(KhasraPlot.map_version_id == version_id)
            )
            or 0
        )

    def add(self, plot: KhasraPlot) -> None:
        self._s.add(plot)
        self._s.flush()

    def delete(self, plot: KhasraPlot) -> None:
        self._s.delete(plot)
        self._s.flush()

    def delete_for_version(self, version_id: uuid.UUID) -> int:
        plots = self.list_for_version(version_id)
        for p in plots:
            self._s.delete(p)
        self._s.flush()
        return len(plots)
