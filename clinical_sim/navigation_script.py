"""Deterministic chart navigation provider shared by the CLI and host guard."""
import json
import re


class NavigationScript:
    """Read each visible page and open directory entries. No reference access or clinical inference."""
    def __init__(self, task):
        self.task = task
        self.offset = 0
        self.documents = []
        self.call = 0

    def complete(self, payload, timeout):
        if self.call and self.offset is not None:
            lines = payload['messages'][-1]['content'].splitlines()
            header = json.loads(next(line for line in lines if line.startswith('{')))
            if header['name'] != self.task or header['offset'] != self.offset:
                raise ValueError('Unexpected page')
            self.offset = header['next_offset']
            if self.task == 'documentation':
                self.documents.extend(match[1] for line in lines
                                      if (match := re.match(r'^\[((?:DiagnosticReport|DocumentReference)/[\w.-]+)\]', line)))
        if self.offset is not None:
            name, args = 'clinical_view', dict(view=self.task, offset=self.offset)
        elif self.documents:
            kind, identity = self.documents.pop(0).split('/')
            name, args = 'fhir_read', dict(resource_type=kind, id=identity)
        else:
            return {'choices': [{'message': {'role': 'assistant', 'content': 'Scripted navigation only.'}}]}
        self.call += 1
        call = dict(id=f'call-{self.call}', type='function', function=dict(name=name, arguments=json.dumps(args)))
        return {'choices': [{'message': dict(role='assistant', content=None, tool_calls=[call])}]}
