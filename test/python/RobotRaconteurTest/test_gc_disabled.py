import gc
import threading
import time

import numpy as np
import pytest
import RobotRaconteur as RR

from RobotRaconteur import RobotRaconteurPython as RRN

# cSpell: ignore isenabled

# Real-time programs such as robot drivers disable the garbage collector so that it does not stop their threads. The
# module must then release everything by reference count: an operation that is repeated must not leave reference cycles.

_robdef = """
service experimental.gc_disabled_test

struct teststruct
    field double a
    field double[] b
    field varvalue{string} c
end

pod testpod
    field double[10-] a
end

object subobj
    property double d1
end

object testobj
    property double d1
    property teststruct s1
    function double add(double a, double b)
    function void fail()
    function double{generator} gen()
    event evt1(double a)
    objref subobj o1
    objref subobj{int32} o2
    callback double cb1(double a)
    pipe teststruct p1 [readonly]
    wire teststruct w1 [readonly]
    memory double[] m1
    memory testpod[] m2
end
"""

# An object with the same name as the one above, and different members
_robdef2 = """
service experimental.gc_disabled_test2

object testobj
    property double d2
    function void add(double a)
end
"""

_repeat = 30


class _subobj_impl(object):
    def __init__(self):
        self.d1 = 5.0


class _gen_impl(object):
    def __init__(self):
        self.n = 0

    def Next(self):
        self.n += 1
        if self.n > 3:
            raise RR.StopIterationException("")
        return float(self.n)

    def Abort(self):
        pass

    def Close(self):
        pass


class _testobj_impl(object):
    def __init__(self, node):
        self.d1 = 1.0
        self.s1 = _new_struct(node)
        self.m1 = RR.ArrayMemory(np.zeros((10,)))
        self.m2 = RR.ArrayMemory(np.zeros((10,), dtype=node.GetPodDType("experimental.gc_disabled_test.testpod")))
        self.sub = _subobj_impl()

    def add(self, a, b):
        self.last_endpoint = RR.ServerEndpoint.GetCurrentEndpoint()
        return a + b

    def fail(self):
        raise RR.InvalidOperationException("test error")

    def gen(self):
        return _gen_impl()

    def get_o1(self):
        return self.sub, "experimental.gc_disabled_test.subobj"

    def get_o2(self, ind):
        return self.sub, "experimental.gc_disabled_test.subobj"


class _testobj2_impl(object):
    def __init__(self):
        self.d2 = 2.0

    def add(self, a):
        self.d2 += a


def _new_struct(node):
    s = node.NewStructure("experimental.gc_disabled_test.teststruct")
    s.a = 1.0
    s.b = np.zeros((4,))
    s.c = {"v": RR.VarValue(3.0, "double")}
    return s


class _nodes(object):
    def __init__(self):
        self.server = RR.RobotRaconteurNode()
        self.server.Init()
        self.server.SetNodeName("gc_disabled_server")
        self.client = RR.RobotRaconteurNode()
        self.client.Init()

    def __enter__(self):
        t1 = RR.IntraTransport(self.server)
        self.server.RegisterTransport(t1)
        t1.StartServer()
        self.client.RegisterTransport(RR.IntraTransport(self.client))
        self.server.RegisterServiceType(_robdef)
        self.server.RegisterServiceType(_robdef2)
        self.obj = _testobj_impl(self.server)
        self.server.RegisterService("s1", "experimental.gc_disabled_test.testobj", self.obj)
        self.server.RegisterService("s2", "experimental.gc_disabled_test2.testobj", _testobj2_impl())
        return self

    def __exit__(self, etype, value, tb):
        self.client.Shutdown()
        self.server.Shutdown()

    def url(self, service="s1"):
        return "rr+intra:///?nodename=gc_disabled_server&service=" + service

    def connect(self, service="s1"):
        return self.client.ConnectService(self.url(service))


def _settle():
    # Directors are released on Robot Raconteur threads, after the operations that held them complete
    last = -1
    for _ in range(100):
        time.sleep(0.05)
        count = RRN.PythonObjectHeap.GetObjectCount()
        if count == last:
            return
        last = count


def _cyclic_garbage(f):
    # Repeat an operation with the garbage collector disabled, and return the objects that only it can release
    was_enabled = gc.isenabled()
    for _ in range(3):
        f()
    _settle()
    gc.collect()
    gc.disable()
    try:
        for _ in range(_repeat):
            f()
        _settle()
        gc.set_debug(gc.DEBUG_SAVEALL)
        gc.collect()
        return list(gc.garbage)
    finally:
        gc.set_debug(0)
        del gc.garbage[:]
        if was_enabled:
            gc.enable()


def _assert_no_garbage(f):
    garbage = _cyclic_garbage(f)
    # Structure and stub types are cached while the garbage collector is disabled, so each type may be found once. A
    # type for each repetition is a leak.
    types = [x for x in garbage if isinstance(x, type)]
    assert len(types) < 5
    assert len(garbage) < 5 * _repeat


def test_gc_disabled_members():
    with _nodes() as n:
        c = n.connect()

        def f():
            c.d1 = 2.0
            assert c.d1 == 2.0
            c.s1 = c.s1
            assert c.add(1.0, 2.0) == 3.0
            with pytest.raises(RR.InvalidOperationException):
                c.fail()
            assert c.gen().NextAll() == [1.0, 2.0, 3.0]
            c.m1.Read(0, np.zeros((5,)), 0, 5)
            done = threading.Event()
            c.async_add(1.0, 2.0, lambda ret, err: done.set())
            assert done.wait(5)
        _assert_no_garbage(f)


def test_gc_disabled_streaming():
    with _nodes() as n:
        c = n.connect()
        ep = c.p1.Connect(-1)
        w = c.w1.Connect()

        def f():
            s = _new_struct(n.server)
            n.obj.w1.OutValue = s
            n.obj.p1.SendPacket(s)
            assert ep.ReceivePacketWait(5).a == 1.0
            assert w.WaitInValueValid(5)
            assert w.InValue.a == 1.0
        _assert_no_garbage(f)


def test_gc_disabled_connect():
    with _nodes() as n:
        def f():
            c = n.connect()
            ep = c.p1.Connect(-1)
            w = c.w1.Connect()
            assert c.get_o1().d1 == 5.0
            assert c.get_o2(3).d1 == 5.0
            n.client.DisconnectService(c)
        _assert_no_garbage(f)


def test_gc_disabled_subscription():
    with _nodes() as n:
        def f():
            sub = n.client.SubscribeService(n.url())
            wire_sub = sub.SubscribeWire("w1")
            pipe_sub = sub.SubscribePipe("p1")
            assert sub.GetDefaultClientWait(5).d1 == 1.0
            wire_sub.Close()
            pipe_sub.Close()
            sub.Close()
        _assert_no_garbage(f)


def test_stubs_share_type_not_state():
    with _nodes() as n:
        c1 = n.connect()
        c2 = n.connect()
        assert type(c1) is type(c2)
        assert type(c1).__name__ == "testobj"
        assert c1.rrinnerstub is not c2.rrinnerstub
        for name in ("evt1", "p1", "w1", "cb1", "m1", "m2"):
            assert getattr(c1, name) is getattr(c1, name)
            assert getattr(c1, name) is not getattr(c2, name)

        fired = [threading.Event(), threading.Event()]
        c1.evt1 += lambda a: fired[0].set()
        c2.evt1 += lambda a: fired[1].set()
        with pytest.raises(RuntimeError):
            c1.evt1 = c2.evt1
        with pytest.raises(AttributeError):
            c1.p1 = c2.p1
        n.obj.evt1.fire(1.0)
        assert fired[0].wait(5)
        assert fired[1].wait(5)

        c1.cb1.Function = lambda a: a + 1
        c2.cb1.Function = lambda a: a + 2
        for c, expected in ((c1, 2.0), (c2, 3.0)):
            c.add(1.0, 2.0)
            assert n.obj.cb1.GetClientFunction(n.obj.last_endpoint)(1.0) == expected
        del c

        # The class must not depend on the connection it was created for
        n.client.DisconnectService(c1)
        del c1
        gc.collect()
        assert c2.add(1.0, 2.0) == 3.0
        assert c2.s1.a == 1.0
        assert c2.get_o1().d1 == 5.0
        buf = np.zeros((4,), dtype=n.client.GetPodDType("experimental.gc_disabled_test.testpod", c2))
        c2.m2.Read(0, buf, 0, 4)


def test_stub_types_same_name_different_members():
    with _nodes() as n:
        c1 = n.connect()
        c2 = n.connect("s2")
        assert type(c1) is not type(c2)
        assert type(c1).__name__ == type(c2).__name__
        assert c1.add(1.0, 2.0) == 3.0
        assert c2.add(1.0) is None
        assert c2.d2 == 3.0
        assert not hasattr(c2, "d1")


def test_varlen_pod_dtype_does_not_leak():
    tracemalloc = pytest.importorskip("tracemalloc")
    node = RR.RobotRaconteurNode()
    node.Init()
    try:
        node.RegisterServiceType(_robdef)

        def f():
            for _ in range(2000):
                node.GetPodDType("experimental.gc_disabled_test.testpod")
        tracemalloc.start()
        try:
            f()
            before = tracemalloc.get_traced_memory()[0]
            f()
            after = tracemalloc.get_traced_memory()[0]
        finally:
            tracemalloc.stop()
        # Each call leaked a dtype object, about 100 bytes
        assert after - before < 50000
    finally:
        node.Shutdown()
