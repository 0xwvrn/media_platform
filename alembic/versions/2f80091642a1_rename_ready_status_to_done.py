"""rename ready status to done

Revision ID: 2f80091642a1
Revises: 1ff0e8ec0ffc
Create Date: 2026-12-23 21:59:06.651268

"""

from typing import Sequence, Union

from alembic import op

revision: str = "2f80091642a1"
down_revision: Union[str, Sequence[str], None] = "1ff0e8ec0ffc"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.execute("ALTER TYPE media_status RENAME VALUE 'READY' TO 'DONE'")


def downgrade() -> None:
    op.execute("ALTER TYPE media_status RENAME VALUE 'DONE' TO 'READY'")
