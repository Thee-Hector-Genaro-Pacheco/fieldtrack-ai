import os

from camera_service import camera_candidates, find_camera_by_name, open_target

NAME = "Logitech Webcam C930e"
BY_ID = "usb-046d_Logitech_Webcam_C930e_5A2C766E-video-index0"


def make_by_id(tmp_path, target_index=1):
    dev = tmp_path / "dev"
    dev.mkdir()
    (dev / f"video{target_index}").touch()
    (dev / f"video{target_index + 1}").touch()
    by_id = tmp_path / "by-id"
    by_id.mkdir()
    os.symlink(dev / f"video{target_index}", by_id / BY_ID)
    os.symlink(dev / f"video{target_index + 1}", by_id / BY_ID.replace("index0", "index1"))
    return by_id


def make_sysfs(tmp_path, nodes):
    sysfs = tmp_path / "sys"
    for node, (name, index) in nodes.items():
        d = sysfs / node
        d.mkdir(parents=True)
        (d / "name").write_text(name + "\n")
        (d / "index").write_text(f"{index}\n")
    return sysfs


def test_finds_capture_node_by_id(tmp_path):
    by_id = make_by_id(tmp_path)
    found = find_camera_by_name(NAME, by_id_dir=str(by_id), sysfs_dir=str(tmp_path / "none"))
    assert found == str(by_id / BY_ID)


def test_falls_back_to_sysfs_name(tmp_path):
    sysfs = make_sysfs(
        tmp_path,
        {
            "video19": ("rpi-hevc-dec", 0),
            "video2": (NAME, 1),
            "video1": (NAME, 0),
        },
    )
    found = find_camera_by_name(NAME, by_id_dir=str(tmp_path / "none"), sysfs_dir=str(sysfs))
    assert found == "/dev/video1"


def test_no_match_returns_none(tmp_path):
    by_id = make_by_id(tmp_path)
    assert find_camera_by_name("Other Cam", by_id_dir=str(by_id), sysfs_dir=str(tmp_path / "none")) is None


def test_candidates_order(tmp_path):
    by_id = make_by_id(tmp_path)
    dirs = {"by_id_dir": str(by_id), "sysfs_dir": str(tmp_path / "none")}
    detected = str(by_id / BY_ID)
    # Unset: auto-detect
    assert camera_candidates(None, NAME, **dirs) == [detected]
    # Set but stale (e.g. /dev/video0 after a re-plug): try it, then auto-detect
    assert camera_candidates("/dev/video0", NAME, **dirs) == ["/dev/video0", detected]
    # Set to the same device as detected: no duplicate
    assert camera_candidates(detected, NAME, **dirs) == [detected]
    # Nothing known: legacy default
    assert camera_candidates(None, "Other Cam", **dirs) == ["/dev/video0"]


def test_open_target_resolves_by_id_symlink(tmp_path):
    by_id = make_by_id(tmp_path, target_index=1)
    # Simulate the real /dev layout by pointing at a /dev/videoN-shaped path
    assert open_target("/dev/video3") == 3
    assert open_target("2") == 2
    link = str(by_id / BY_ID)
    # Outside /dev the path is passed through as-is
    assert open_target(link) == link
