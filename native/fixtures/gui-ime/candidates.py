"""Deterministic IBus engine for testing the system candidate panel."""

import gi

gi.require_version("IBus", "1.0")
from gi.repository import GLib, IBus


class CandidateEngine(IBus.Engine):
    choices = ("候補一", "候補二", "候補三")
    visible = False

    def do_process_key_event(self, keyval, _keycode, state):
        if state & IBus.ModifierType.RELEASE_MASK:
            return False
        if keyval == IBus.KEY_F8:
            table = IBus.LookupTable.new(len(self.choices), 0, True, False)
            for choice in self.choices:
                table.append_candidate(IBus.Text.new_from_string(choice))
            self.update_lookup_table(table, True)
            self.visible = True
            return True
        if not self.visible or keyval != IBus.KEY_2:
            return False
        self.commit_text(IBus.Text.new_from_string(self.choices[1]))
        self.hide_lookup_table()
        self.visible = False
        return True


IBus.init()
bus = IBus.Bus.new()
assert bus.is_connected()
factory = IBus.Factory.new(bus.get_connection())
engine = "aila-candidates"
factory.add_engine(engine, CandidateEngine)
component = IBus.Component.new("org.freedesktop.IBus.AilaTest", "Aila candidate probe",
                               "1", "Apache-2.0", "Aila", "", "", "")
component.add_engine(IBus.EngineDesc.new(engine, "Aila candidates", "", "ja", "Apache-2.0", "Aila", "", "us"))
assert bus.register_component(component)
print("READY", flush=True)
GLib.MainLoop().run()
