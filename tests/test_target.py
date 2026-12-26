"""Acting on the right thing or on nothing, against the fake world."""


def test_fake_world_runs_the_real_engine(world):
    save = world.button("Save")
    world.app("Notes", world.window("Doc", save, world.field("Name", "old")))
    assert 'button "Save"' in world.ok("snapshot")
    world.ok("click", "find=save")
    assert world.did("AXPress") == ["Save"] and not world.events
    assert "new" in world.ok("type", "find=name", "new")
