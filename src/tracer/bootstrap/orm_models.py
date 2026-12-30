"""Every table model, gathered so Alembic can compare them with the database.

Each module's persistence models register themselves on ``Base.metadata`` when imported.
When a module gains tables, import its models module here; autogenerate will then see them.
"""

import tracer.modules.decisioning.adapters.persistence.models
import tracer.modules.execution.adapters.persistence.models
import tracer.modules.governance.adapters.persistence.models
import tracer.modules.ingestion.adapters.persistence.models
import tracer.modules.knowledge.adapters.persistence.graph_models
import tracer.modules.knowledge.adapters.persistence.models
import tracer.modules.memory.adapters.persistence.models
import tracer.modules.orchestration.adapters.persistence.models
import tracer.modules.retrieval.adapters.persistence.models
import tracer.modules.supply_chain.adapters.persistence.models
import tracer.platform.messaging.models
import tracer.platform.model_gateway.call_log  # noqa: F401
from tracer.platform.database.base import Base

metadata = Base.metadata
