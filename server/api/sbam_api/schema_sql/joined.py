"""Schema SQL source on the joined command (FDE role, tenant-context lease). Reads the uploaded .sql
object (read-only storage access, no write effect outside the database) and writes the schema
version + audit in the command's one commit. Not mounted by default (`app.state.joined_commands`).
"""

import uuid

from sbam_contracts.schema_sql import SchemaSqlSourcePut, WorkflowSchemaSql
from sqlalchemy.orm import Session

from sbam_api.core.auth import CurrentUser
from sbam_api.core.joined_command import run_joined
from sbam_api.core.logging import operation_correlation
from sbam_api.identity.joined_runtime import JoinedCommandRuntime
from sbam_api.identity.session_policy import SessionRole
from sbam_api.projects.joined import require_fde_active
from sbam_api.schema_sql import service
from sbam_api.storage.base import StorageBackend


def set_source_via_runtime(
    runtime: JoinedCommandRuntime,
    storage: StorageBackend,
    user: CurrentUser,
    project_id: uuid.UUID,
    workflow_id: uuid.UUID,
    body: SchemaSqlSourcePut,
    key: str | None,
) -> WorkflowSchemaSql:
    operation = key or "op-" + uuid.uuid4().hex

    def business(session: Session) -> WorkflowSchemaSql:
        require_fde_active(session, user, project_id)
        with operation_correlation(operation):
            return service.set_source(session, storage, user, project_id, workflow_id, body)

    return run_joined(
        runtime,
        user,
        business,
        command="schema_sql_source_set",
        payload=[str(project_id), str(workflow_id), body.model_dump(mode="json")],
        key=operation,
        role=SessionRole.FDE,
    )
