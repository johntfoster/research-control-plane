from research_control_plane.env_store import inventory


def test_inventory_live_reference_and_comparison(tmp_path):
    entries = []
    for index in (1, 2):
        entry = tmp_path / "moose" / (str(index) * 64)
        (entry / "prefix").mkdir(parents=True)
        (entry / "refs").mkdir()
        (entry / "ready").touch()
        (entry / "platform").write_text("aarch64\ncc\n")
        (entry / "declaration").write_text(f"commit: {index}\n")
        entries.append(entry)
    link = tmp_path / "test-worktree-link"
    link.symlink_to(entries[0] / "prefix")
    (entries[0] / "refs/id").write_text(f"{link}\n")
    result = inventory(tmp_path)
    assert result["entries"][0]["refs"] == [str(link)]
    assert result["unreferenced"] == ["2" * 64]
    assert result["comparison_candidates"][0]["changed_sections"] == ["commit"]
