"""An application built by a test is freed once the test is over (#230, PR 4c).

FastAPI keys its callable-classification caches on the endpoints themselves; the endpoints of
`create_app` are closures over their application, so every application built by the suite stayed
reachable. Thousands of them made each full collection last 10 s or more late in the suite, which
starved timed tests (test_nodes, test_serving_tailnet) on CI."""

import gc
import weakref

from conftest import ActorClient, release_fastapi_caches, tailscale_json

from nexus.app import create_app


def test_a_closed_application_is_freed_once_the_caches_are_released(settings):
    with ActorClient(create_app(settings, nodes_runner=tailscale_json)) as client:
        assert client.get("/api/health").status_code == 200
        app = weakref.ref(client.app)
    del client

    release_fastapi_caches()
    gc.collect()

    assert app() is None
