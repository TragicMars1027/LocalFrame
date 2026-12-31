"""A read-through, in-memory editing session for LocalFrame preferences."""


class PreviewPreferences:
    def __init__(self, saved):
        self.saved = saved
        self.pending = {}

    def value(self, key, defaultValue=None, type=None):
        if key in self.pending:
            value = self.pending[key]
            return value if type is None else type(value)
        if type is None:
            return self.saved.value(key, defaultValue)
        return self.saved.value(key, defaultValue, type=type)

    def setValue(self, key, value):
        self.pending[key] = value

    def sync(self):
        # Workbench controls can request sync during a preview; only Apply saves.
        pass

    def commit(self):
        if self.pending:
            for key, value in self.pending.items():
                self.saved.setValue(key, value)
            self.saved.sync()
            self.pending.clear()
