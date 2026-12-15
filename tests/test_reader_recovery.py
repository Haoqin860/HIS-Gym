from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

from native_ext.recovery import residuals


class Recovery(TestCase):
    def test_read_only_scope(self):
        with TemporaryDirectory() as folder:
            path=Path(folder)
            proc=path/'proc'
            proc.mkdir()
            for name,args in (("8", ["/usr/bin/python3","/reader.py"]),
                              ("7", ["/usr/bin/python3","-Bu","/reader.py"]),
                              ("stat", ["-Bu","/reader.py"])):
                d=proc/name
                d.mkdir()
                (d/"cmdline").write_bytes("\0".join(args).encode())
            target=path/'hisg.abc/work/reader-setup'
            target.mkdir(parents=True)
            (path/'other/work/reader-setup').mkdir(parents=True)
            (path/'hisg.link').symlink_to(path/'other',target_is_directory=True)
            self.assertEqual(residuals(path,proc), {"reader_scratch":1,"reader_workers":1})
            self.assertTrue(target.exists())
            self.assertTrue((proc/"7"/"cmdline").read_bytes())
