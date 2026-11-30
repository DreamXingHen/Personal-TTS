import asyncio
import unittest
from unittest.mock import patch
import server

class IdleTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        server._idle.update(active=0, last=0)

    async def test_active_stream_not_closed_and_timer_resets_after_completion(self):
        entered, finish = asyncio.Event(), asyncio.Event()
        async def inner(scope, receive, send):
            entered.set()
            await finish.wait()
        middleware = server.ActivityMiddleware(inner)
        running = asyncio.create_task(middleware({'type':'http','method':'POST'}, None, None))
        await entered.wait()
        self.assertEqual(server._idle['active'], 1)
        dummy = type('Dummy', (), {'should_exit':False})()
        with patch.object(server, 'IDLE_SECONDS', 0.2), patch.object(server, '_uvicorn_server', dummy):
            watcher=asyncio.create_task(server._idle_watch())
            await asyncio.sleep(0.35)
            self.assertFalse(dummy.should_exit)
            finish.set(); await running
            self.assertEqual(server._idle['active'], 0)
            self.assertFalse(dummy.should_exit)
            await asyncio.wait_for(watcher, timeout=2)
            self.assertTrue(dummy.should_exit)

    async def test_health_poll_does_not_reset_idle(self):
        async def inner(scope, receive, send): pass
        await server.ActivityMiddleware(inner)({'type':'http','method':'GET'}, None, None)
        self.assertEqual(server._idle['last'], 0)

    async def test_failure_releases_active_counter(self):
        async def inner(scope, receive, send): raise ValueError('bad')
        with self.assertRaises(ValueError):
            await server.ActivityMiddleware(inner)({'type':'http','method':'POST'}, None, None)
        self.assertEqual(server._idle['active'], 0)
        self.assertGreater(server._idle['last'], 0)
