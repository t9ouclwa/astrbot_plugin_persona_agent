import hashlib
import json
from pathlib import Path
import tempfile
import unittest
import zipfile
from scripts.package_source import sources, package


class ExportTests(unittest.TestCase):
    def fixture(self, folder):
        root=Path(folder)
        for name,content in [('README.md','source'),('agent_workbench/server.py','# source'),
                             ('agent_workbench/static/app.js','// source'),
                             ('runtime/access-key.txt','private-test-value'),
                             ('runtime/memory.sqlite3','private-test-data'),
                             ('agent_workbench/private/notes.md','private-test-notes')]:
            path=root/name;path.parent.mkdir(parents=True,exist_ok=True);path.write_text(content)
        return root

    def test_archive_is_reproducible_and_excludes_runtime_and_nested_private_data(self):
        with tempfile.TemporaryDirectory() as folder:
            root=self.fixture(folder)
            first,second=root/'one.zip',root/'two.zip'
            package(first,root);package(second,root)
            self.assertEqual(first.read_bytes(),second.read_bytes())
            with zipfile.ZipFile(first) as archive:
                self.assertEqual(len(archive.namelist()),4)
                manifest=json.loads(archive.read('agent-workbench/SOURCE_MANIFEST.json'))
                for name,digest in manifest.items():
                    self.assertEqual(hashlib.sha256(archive.read('agent-workbench/'+name)).hexdigest(),digest)
                self.assertFalse(any('private-test-' in archive.read(name).decode() for name in archive.namelist()))

    def test_credential_like_source_is_rejected_without_printing_value(self):
        with tempfile.TemporaryDirectory() as folder:
            root=self.fixture(folder)
            (root/'README.md').write_text('sk-'+'a'*32)
            with self.assertRaisesRegex(ValueError,'README.md') as caught:
                sources(root)
            self.assertNotIn('a'*32,str(caught.exception))


if __name__=='__main__':unittest.main()
