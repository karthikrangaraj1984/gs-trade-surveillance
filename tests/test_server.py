def test_server_imports():
    from surv import server
    assert server.mcp is not None
