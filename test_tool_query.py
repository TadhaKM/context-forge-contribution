#!/usr/bin/env python
"""Quick test to debug tool querying."""
from mcpgateway.db import SessionLocal, Tool as DbTool, Server as DbServer
from sqlalchemy import select
from sqlalchemy.orm import joinedload
import uuid

db = SessionLocal()

# Create test tool  
server = DbServer(id=str(uuid.uuid4()), name='test-server', enabled=True)
db.add(server)

tool = DbTool(
    id=str(uuid.uuid4()),
    original_name='test_tool',
    custom_name='test_tool',
    custom_name_slug='test_tool',
    description='Test',
    input_schema={},
    enabled=True,
    visibility='public',
)
tool.name = 'test_tool'
tool.servers.append(server)
db.add(tool)
db.commit()

print(f"Created tool with name: {tool.name}")
print(f"Tool _computed_name: {tool._computed_name}")

# Try to query it
query = select(DbTool).options(joinedload(DbTool.servers)).where(
    DbTool.name == 'test_tool', 
    DbTool.enabled == True
)
result = db.execute(query)
found = result.scalars().first()

print(f"Found tool: {found}")
if found:
    print(f"Found tool name: {found.name}")
    print(f"Found tool _computed_name: {found._computed_name}")
else:
    print("Tool NOT found!")
    
    # Try querying all tools
    all_query = select(DbTool)
    all_result = db.execute(all_query)
    all_tools = all_result.scalars().all()
    print(f"Total tools in DB: {len(all_tools)}")
    for t in all_tools:
        print(f"  - {t.name} (_computed_name={t._computed_name}, enabled={t.enabled})")

db.close()
