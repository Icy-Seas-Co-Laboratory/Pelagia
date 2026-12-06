"""Admission fingerprints the private snapshot actually consumed by import."""
import hashlib
import os
from pathlib import Path
import pytest
from Pelagia.services.roi_interchange import _snapshot_admitted_source, _validated_copy
from test_roi_interchange_contract import _classification


def test_file_name_swap_after_open_cannot_change_admitted_bytes(tmp_path,monkeypatch):
    source=tmp_path/'source.sqlite'; _classification(source)
    original=source.read_bytes(); replacement=tmp_path/'replacement.sqlite'; _classification(replacement)
    assert replacement.read_bytes()!=original
    real_open=os.open
    swapped=False
    def open_then_swap(path,flags,*args,**kwargs):
        nonlocal swapped
        descriptor=real_open(path,flags,*args,**kwargs)
        if Path(path)==source and not swapped:
            swapped=True
            os.replace(replacement,source)
        return descriptor
    monkeypatch.setattr(os,'open',open_then_swap)
    admitted,digest,size=_snapshot_admitted_source(source,tmp_path/'private-spool')
    assert swapped and source.read_bytes()!=original
    assert admitted.read_bytes()==original
    assert digest==hashlib.sha256(original).hexdigest() and size==len(original)


def test_directory_snapshot_rejects_symlink_members(tmp_path):
    root=tmp_path/'portable';root.mkdir()
    outside=tmp_path/'outside';outside.write_bytes(b'private data')
    (root/'member').symlink_to(outside)
    with pytest.raises(OSError):
        _snapshot_admitted_source(root,tmp_path/'spool')


def test_validation_consumes_private_snapshot_after_source_is_replaced(tmp_path,monkeypatch):
    from Pelagia.services import roi_interchange
    source=tmp_path/'source.sqlite';_classification(source)
    original=source.read_bytes()
    snapshot=roi_interchange._snapshot_admitted_source
    def copy_then_replace(path,destination):
        result=snapshot(path,destination)
        path.write_bytes(b'not the admitted SQLite')
        return result
    monkeypatch.setattr(roi_interchange,'_snapshot_admitted_source',copy_then_replace)
    temporary,connection,metadata=_validated_copy(source)
    try:
        assert connection.execute('SELECT count(*) FROM dataset_items').fetchone()[0]==1
        assert metadata['admitted_source_sha256']==hashlib.sha256(original).hexdigest()
    finally:
        connection.close();temporary.unlink()


def test_directory_snapshot_rejects_fifo_without_waiting_for_a_writer(tmp_path):
    from Pelagia.services.roi_interchange import RoiInterchangeError
    root=tmp_path/'portable';root.mkdir()
    os.mkfifo(root/'pipe')
    with pytest.raises(RoiInterchangeError,match='regular files'):
        _snapshot_admitted_source(root,tmp_path/'spool')
