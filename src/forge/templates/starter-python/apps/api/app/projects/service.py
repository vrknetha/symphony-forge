import base64
import binascii
import json

# forge:feature:collections-imports:start
from collections.abc import Callable, Sequence

# forge:feature:collections-imports:end
from datetime import UTC, datetime
from decimal import Decimal

# forge:feature:type-imports:start
# forge:feature:type-imports:end
from typing import Any
from uuid import UUID, uuid7

from sqlalchemy import and_, func, literal, or_, select
from sqlalchemy.orm import Session as DbSession

from app.auth import account_emails
from app.core import AccountPrincipal, ApiError, has_permission
from app.history import HistoryEntry, HistoryService, Subject

# forge:feature:link-imports:start
# forge:feature:link-imports:end
from app.projects.models import Project as Model
from app.projects.permissions import PROJECT_PERMISSIONS
from app.projects.schema import (
    Project,
    ProjectExportQuery,
    ProjectInput,
    ProjectListQuery,
    ProjectListResponse,
    ProjectPaging,
)

# The changes route returns this many entries, newest first.
RECENT_CHANGES = 5
# The list counts up to this many rows before showing "More than 10,000".
TOTAL_CAP = 10_000
# These defaults describe Projects. Forge substitutes the new feature's fields.
# forge:feature:field-metadata:start
SORT_COLUMNS: dict[str, Any] = {
    "name": Model.name,
    "status": Model.status,
    "createdAtUtc": Model.created_at_utc,
    "updatedAtUtc": Model.updated_at_utc,
}
SORT_ATTRIBUTES = {
    "name": "name",
    "status": "status",
    "createdAtUtc": "created_at_utc",
    "updatedAtUtc": "updated_at_utc",
}
NULLABLE_SORT_FIELDS: tuple[str, ...] = ()
FIELD_LABELS = {"name": "Name", "status": "Status"}
DECIMAL_FIELDS: tuple[str, ...] = ()
MONEY_FIELDS: tuple[str, ...] = ()
NAME_ATTRIBUTE = "name"
# forge:feature:field-metadata:end
STORED_FIELDS = tuple(
    name
    for name in Project.model_fields
    if name not in {"created_by_email", "modified_by_email", "deleted_by_email"}
)


def _encode_cursor(sort_by: str, item: Model) -> str:
    value = getattr(item, SORT_ATTRIBUTES[sort_by])
    text = value.isoformat() if hasattr(value, "isoformat") else str(value)
    raw = json.dumps(
        [sort_by, text if value is not None else None, str(item.id)], ensure_ascii=False
    ).encode()
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode()


def _decode_cursor(sort_by: str, cursor: str, field: str) -> tuple[Any, UUID]:
    try:
        raw = base64.urlsafe_b64decode(cursor + "=" * (-len(cursor) % 4))
        cursor_sort, text, cursor_id = json.loads(raw)
        if (
            cursor_sort == sort_by
            and (text is None or isinstance(text, str))
            and isinstance(cursor_id, str)
        ):
            if text is None:
                if sort_by in NULLABLE_SORT_FIELDS:
                    return None, UUID(cursor_id)
                raise ValueError()
            # forge:feature:cursor-parsers:start
            if sort_by in ("createdAtUtc", "updatedAtUtc"):
                value = datetime.fromisoformat(text)
                if value.tzinfo is None:
                    raise ValueError()
                return value, UUID(cursor_id)
            if sort_by in ("name", "status"):
                return text, UUID(cursor_id)
            # forge:feature:cursor-parsers:end
    # forge:feature:cursor-errors:start
    except binascii.Error, ValueError, TypeError:
        # forge:feature:cursor-errors:end
        pass
    raise ApiError(
        400,
        "VALIDATION_ERROR",
        "Check the fields and try again.",
        {
            "fieldErrors": [
                {"field": field, "reason": "Open the first page of the list again."}
            ]
        },
    )


def _change_summary(item: Model, input_data: ProjectInput) -> str:
    changes: list[str] = []
    for field, label in FIELD_LABELS.items():
        before, after = getattr(item, field), getattr(input_data, field)
        if field in DECIMAL_FIELDS and after is not None:
            after = Decimal(after)
        if before != after:
            if field in MONEY_FIELDS:
                currency = getattr(item, field + "_currency")
                before = f"{currency} {before}" if before is not None else before
                after = f"{currency} {after}" if after is not None else after
            changes.append(f"{label} changed from {before} to {after}")
    return "; ".join(changes)


def _search_pattern(term: str) -> str:
    escaped = term.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    return f"%{escaped}%"


def _sees_deleted(account: AccountPrincipal) -> bool:
    return has_permission(account.role, PROJECT_PERMISSIONS.restore)


def _filters(account: AccountPrincipal, query: ProjectExportQuery) -> list[Any]:
    filters: list[Any] = [Model.organisation_id == account.organisation_id]
    if not (query.deleted == "yes" and _sees_deleted(account)):
        filters.append(Model.deleted_at_utc.is_(None))
    if query.search:
        # forge:feature:search:start
        filters.append(Model.name.ilike(_search_pattern(query.search), escape="\\"))
        # forge:feature:search:end
    # forge:feature:filters:start
    if query.status is not None:
        filters.append(Model.status == query.status)
    # forge:feature:filters:end
    return filters


class ProjectService:
    def __init__(
        self,
        db: DbSession,
        # forge:feature:mcp:start
        *,
        after_create: Callable[[DbSession, UUID], None] | None = None,
        # forge:feature:mcp:end
    ) -> None:
        self.db = db
        self.history = HistoryService(db)
        # forge:feature:mcp:start
        self.after_create = after_create
        # forge:feature:mcp:end

    def _responses(self, items: Sequence[Model]) -> list[Project]:
        """Auth owns the accounts, so their emails come through its public service."""
        emails = account_emails(
            self.db,
            {
                account_id
                for item in items
                for account_id in (
                    item.created_by_account_id,
                    item.modified_by_account_id,
                    item.deleted_by_account_id,
                )
                if account_id is not None
            },
        )
        return [
            Project.model_validate(
                {
                    name: str(value)
                    if name in DECIMAL_FIELDS and value is not None
                    else value
                    for name in STORED_FIELDS
                    for value in (getattr(item, name),)
                }
                | {
                    "created_by_email": emails[item.created_by_account_id],
                    "modified_by_email": emails[item.modified_by_account_id],
                    "deleted_by_email": emails[item.deleted_by_account_id]
                    if item.deleted_by_account_id
                    else None,
                }
            )
            for item in items
        ]

    def _response(self, item: Model) -> Project:
        return self._responses([item])[0]

    def list(
        self, account: AccountPrincipal, query: ProjectListQuery
    ) -> ProjectListResponse:
        filters = _filters(account, query)
        column = SORT_COLUMNS[query.sort_by]
        # Read a previous page backwards, then flip its rows into display order.
        backward = query.before is not None
        cursor = query.before if backward else query.after
        ascending = (query.sort_order == "asc") != backward
        statement = select(Model).where(*filters)
        if cursor is not None:
            value, cursor_id = _decode_cursor(
                query.sort_by, cursor, "before" if backward else "after"
            )
            if value is None:
                ties = and_(
                    column.is_(None),
                    Model.id > cursor_id if ascending else Model.id < cursor_id,
                )
                statement = statement.where(
                    or_(column.is_not(None), ties) if backward else ties
                )
            else:
                bound_value = literal(value, type_=column.type)
                beyond = column > bound_value if ascending else column < bound_value
                ties = and_(
                    column == value,
                    Model.id > cursor_id if ascending else Model.id < cursor_id,
                )
                choices = [beyond, ties]
                if not backward and query.sort_by in NULLABLE_SORT_FIELDS:
                    choices.append(column.is_(None))
                statement = statement.where(or_(*choices))
        order_column = column.asc() if ascending else column.desc()
        order_column = (
            order_column.nulls_first()
            if backward and query.sort_by in NULLABLE_SORT_FIELDS
            else order_column.nulls_last()
        )
        rows = list(
            self.db.scalars(
                statement.order_by(
                    order_column, Model.id.asc() if ascending else Model.id.desc()
                ).limit(query.limit + 1)
            ).all()
        )
        total = (
            self.db.scalar(
                select(func.count()).select_from(
                    select(Model.id).where(*filters).limit(TOTAL_CAP + 1).subquery()
                )
            )
            or 0
        )
        more = len(rows) > query.limit
        page = rows[: query.limit]
        if backward:
            page.reverse()
        has_next = bool(page) and (backward or more)
        has_previous = bool(page) and (more if backward else cursor is not None)
        return ProjectListResponse(
            items=self._responses(page),
            paging=ProjectPaging(
                limit=query.limit,
                next_cursor=_encode_cursor(query.sort_by, page[-1])
                if has_next
                else None,
                previous_cursor=_encode_cursor(query.sort_by, page[0])
                if has_previous
                else None,
                total=min(total, TOTAL_CAP),
                total_capped=total > TOTAL_CAP,
            ),
        )

    def list_all(
        self, account: AccountPrincipal, query: ProjectExportQuery
    ) -> Sequence[Project]:
        items = self.db.scalars(
            select(Model)
            .where(*_filters(account, query))
            .order_by(Model.created_at_utc.desc(), Model.id.asc())
        ).all()
        return self._responses(items)

    def _find(
        self, account: AccountPrincipal, project_id: UUID, *conditions: Any
    ) -> Model:
        item = self.db.scalar(
            select(Model).where(
                Model.id == project_id,
                Model.organisation_id == account.organisation_id,
                *conditions,
            )
        )
        if item is None:
            raise self._not_found()
        return item

    def _live(self, account: AccountPrincipal, project_id: UUID) -> Model:
        return self._find(account, project_id, Model.deleted_at_utc.is_(None))

    def _readable(self, account: AccountPrincipal, project_id: UUID) -> Model:
        if _sees_deleted(account):
            return self._find(account, project_id)
        return self._live(account, project_id)

    def get(self, account: AccountPrincipal, project_id: UUID) -> Project:
        return self._response(self._readable(account, project_id))

    def changes(
        self, account: AccountPrincipal, project_id: UUID
    ) -> Sequence[HistoryEntry]:
        self._readable(account, project_id)
        return self.history.list_for_subject(account, project_id, RECENT_CHANGES)

    # forge:feature:link-methods:start
    # forge:feature:link-methods:end

    # Each change and its history row commit together.
    def create(self, account: AccountPrincipal, input_data: ProjectInput) -> Project:
        # forge:feature:create-links:start
        # forge:feature:create-links:end
        item = Model(
            id=uuid7(),
            organisation_id=account.organisation_id,
            # forge:feature:create-fields:start
            name=input_data.name,
            status=input_data.status,
            # forge:feature:create-fields:end
            created_by_account_id=account.id,
            modified_by_account_id=account.id,
        )
        self.db.add(item)
        self.history.record(
            account,
            "project.created",
            "Created the project",
            Subject(item.id, getattr(item, NAME_ATTRIBUTE)),
        )
        # forge:feature:mcp:start
        if self.after_create is not None:
            self.after_create(self.db, item.id)
        # forge:feature:mcp:end
        self.db.commit()
        self.db.refresh(item)
        return self._response(item)

    def update(
        self, account: AccountPrincipal, project_id: UUID, input_data: ProjectInput
    ) -> Project:
        # forge:feature:update-links:start
        # forge:feature:update-links:end
        item = self._live(account, project_id)
        summary = _change_summary(item, input_data)
        # forge:feature:mcp:start
        if not summary:
            return self._response(item)
        # forge:feature:mcp:end
        # forge:feature:update-fields:start
        item.name = input_data.name
        item.status = input_data.status
        # forge:feature:update-fields:end
        item.modified_by_account_id = account.id
        if summary:
            self.history.record(
                account,
                "project.changed",
                summary,
                Subject(item.id, getattr(item, NAME_ATTRIBUTE)),
            )
        self.db.commit()
        self.db.refresh(item)
        return self._response(item)

    def delete(self, account: AccountPrincipal, project_id: UUID) -> None:
        item = self._live(account, project_id)
        item.deleted_at_utc = datetime.now(UTC)
        item.deleted_by_account_id = account.id
        item.modified_by_account_id = account.id
        self.history.record(
            account,
            "project.deleted",
            "Deleted the project",
            Subject(item.id, getattr(item, NAME_ATTRIBUTE)),
        )
        self.db.commit()

    def restore(self, account: AccountPrincipal, project_id: UUID) -> Project:
        item = self._find(account, project_id, Model.deleted_at_utc.is_not(None))
        item.deleted_at_utc = None
        item.deleted_by_account_id = None
        item.modified_by_account_id = account.id
        self.history.record(
            account,
            "project.restored",
            "Restored the project",
            Subject(item.id, getattr(item, NAME_ATTRIBUTE)),
        )
        self.db.commit()
        self.db.refresh(item)
        return self._response(item)

    @staticmethod
    def _not_found() -> ApiError:
        return ApiError(404, "PROJECT_NOT_FOUND", "The project was not found.")
