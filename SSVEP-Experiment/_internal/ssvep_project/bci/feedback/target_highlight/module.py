def create(config, info):
    def highlight(decision, directory):
        return {"kind": "highlight", "frequency": decision}
    return highlight
