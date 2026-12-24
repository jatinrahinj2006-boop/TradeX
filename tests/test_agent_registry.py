"""Registry checks with trusted local test doubles only."""
import traceback
import unittest
from unittest.mock import PropertyMock, patch

from app.agents.base import AgentRegistryError
from app.agents.registry import AgentRegistry
from app.schemas.agents import AgentType, EXECUTION_ORDER


class MockAgent:
    version = "mock-1"

    def __init__(self, role):
        self.agent_type = role
        self.calls = []
        self.action = lambda request: ()

    def execute(self, request):
        self.calls.append(request)
        return self.action(request)


def agents():
    registry = AgentRegistry()
    members = [MockAgent(role) for role in EXECUTION_ORDER]
    for agent in reversed(members):
        registry.register(agent)
    return registry, members


class RegistryTests(unittest.TestCase):
    def setUp(self):
        self.registry = AgentRegistry()
        self.agent = MockAgent(AgentType.HYPOTHESIS)

    def test_order_and_single_resolution(self):
        registry, members = agents()
        with patch.object(registry, "resolve", wraps=registry.resolve) as resolve:
            entries = registry.resolve_all()
        self.assertEqual([e.agent for e in entries], members)
        self.assertEqual([c.args[0] for c in resolve.call_args_list], list(EXECUTION_ORDER))

    def test_no_defaults(self):
        with self.assertRaises(AgentRegistryError):
            self.registry.resolve_all()

    def test_duplicate_role(self):
        self.registry.register(self.agent)
        with self.assertRaises(AgentRegistryError):
            self.registry.register(MockAgent(self.agent.agent_type))

    def test_same_instance_cannot_fill_two_roles(self):
        self.registry.register(self.agent)
        self.agent.agent_type = AgentType.MARKET_REGIME
        with self.assertRaises(AgentRegistryError):
            self.registry.register(self.agent)

    def test_invalid_role(self):
        for role in ("HYPOTHESIS", "UNKNOWN", None):
            with self.assertRaises(AgentRegistryError):
                self.registry.register(MockAgent(role))

    def test_invalid_version(self):
        for version in ("", " ", " untrimmed", "v" * 65, "v\x00", None, 1):
            self.agent.version = version
            with self.assertRaises(AgentRegistryError):
                self.registry.register(self.agent)

    def test_missing_interface(self):
        with self.assertRaises(AgentRegistryError):
            self.registry.register(object())

    def test_noncallable_execute(self):
        self.agent.execute = 1
        with self.assertRaises(AgentRegistryError):
            self.registry.register(self.agent)

    def test_registered_version_changed(self):
        self.registry.register(self.agent)
        self.agent.version = "mock-2"
        with self.assertRaises(AgentRegistryError):
            self.registry.resolve(self.agent.agent_type)

    def test_registered_role_changed(self):
        self.registry.register(self.agent)
        self.agent.agent_type = AgentType.MARKET_REGIME
        with self.assertRaises(AgentRegistryError):
            self.registry.resolve(AgentType.HYPOTHESIS)

    def test_descriptor_failure_cannot_use_fallback(self):
        class Broken(MockAgent):
            def __getattr__(self, name):
                return {"version": "mock-1", "agent_type": AgentType.HYPOTHESIS}[name]

        agent = Broken(AgentType.HYPOTHESIS)
        for name in ("version", "agent_type"):
            with self.subTest(field=name), patch.object(
                Broken, name, PropertyMock(side_effect=AttributeError("private-marker")), create=True
            ):
                self.assertIsNotNone(getattr(agent, name))
                with self.assertRaises(AgentRegistryError):
                    self.registry.register(agent)

    def test_dynamic_only_metadata(self):
        class Hidden:
            def __getattr__(self, name):
                return {"version": "v1", "agent_type": AgentType.HYPOTHESIS}[name]

            def execute(self, request):
                return ()

        with self.assertRaises(AgentRegistryError):
            self.registry.register(Hidden())

    def test_inconsistent_public_metadata(self):
        class Changed(MockAgent):
            def __getattribute__(self, name):
                if name == field:
                    return replacement
                return super().__getattribute__(name)

        for field, replacement in (("version", "v2"), ("agent_type", AgentType.RISK_RESEARCH)):
            with self.assertRaises(AgentRegistryError):
                self.registry.register(Changed(AgentType.HYPOTHESIS))

    def test_properties_and_slots(self):
        class Local:
            __slots__ = ()
            agent_type = property(lambda self: AgentType.HYPOTHESIS)
            version = property(lambda self: "v1")

            def execute(self, request):
                return ()

        instance = Local()
        self.registry.register(instance)
        self.assertIs(self.registry.resolve(instance.agent_type).agent, instance)

    def test_sanitized_operational_failures(self):
        for field in ("version", "execute", "agent_type"):
            with patch.object(MockAgent, field, PropertyMock(side_effect=OSError("private-marker")), create=True):
                try:
                    self.registry.register(self.agent)
                except AgentRegistryError as error:
                    self.assertNotIn("private-marker", str(error))
                    self.assertNotIn("private-marker", traceback.format_exc())
                else:
                    self.fail("Agent accepted")

    def test_unexpected_error_propagates(self):
        with patch.object(MockAgent, "version", PropertyMock(side_effect=TypeError("bug"))):
            with self.assertRaises(TypeError):
                self.registry.register(self.agent)
