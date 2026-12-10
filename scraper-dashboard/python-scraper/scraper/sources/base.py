class JobSourceAdapter:
    @property
    def transient_errors(self) -> list[str]:
        """Falhas transitórias (rede, 429, 5xx) vistas na coleta; o pipeline as repassa."""
        return self.__dict__.setdefault("_transient_errors", [])

    def record_transient_error(self, message: str) -> None:
        self.transient_errors.append(message[:300])

    def discover(self):
        raise NotImplementedError("Subclasses must implement the discover method.")
    
    def fetch(self, url):
        raise NotImplementedError("Subclasses must implement the fetch method.")
    
    def parse(self, payload):
        raise NotImplementedError("Subclasses must implement the parse method.")
    
    def canonicalize_url(self, url):
        raise NotImplementedError("Subclasses must implement the canonicalize_url method.")
    
    def source_external_id(self, raw_job):
        raise NotImplementedError("Subclasses must implement the source_external_id method.")
    
adapter = JobSourceAdapter()
    
    
