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

    def test_only_authenticated_session_scope(self):
        from native_ext.recovery import openhospital_sessions
        with TemporaryDirectory() as folder:
            root = Path(folder)
            (root/"self").mkdir()
            session="/tmp/hisg.ABxx_77/work/openhospital-abcdef1234"
            (root/"self"/"mountinfo").write_text(session)
            path=root/"hisg.ABxx_77/work/openhospital-abcdef1234"
            path.mkdir(parents=True)
            for k in ("1","2","3","4"):
                proc=root/k
                proc.mkdir()
                (proc/"cmdline").write_text(session if k=="1" else "/path/other")
                (proc/"fd").mkdir()
                if k=="2":
                    (proc/"cwd").symlink_to(session+" (deleted)")
                if k=="3":
                    (proc/"fd/8").symlink_to(session+"/log")
            self.assertEqual(openhospital_sessions(root,root),
                {"session_paths":1,"related_processes":3,"related_mounts":1})
