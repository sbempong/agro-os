import pytest


def test_log_attendance(auth_client, test_cooperative):
    """POST /attendance logs worker attendance."""
    worker = auth_client.post(
        f"/workers/?cooperative_id={test_cooperative.id}",
        json={"name": "Attend Me", "phone": "0241112242"},
    ).json()
    res = auth_client.post(
        f"/attendance/?cooperative_id={test_cooperative.id}",
        json={
            "worker_id": worker["id"],
            "date": "2026-08-01",
            "shift": "morning",
            "hours_worked": 4.0,
        },
    )
    assert res.status_code == 201
    data = res.json()
    assert data["shift"] == "morning"
    assert data["hours_worked"] == 4.0


def test_list_attendance(auth_client, test_cooperative):
    """GET /attendance lists records for cooperative."""
    worker = auth_client.post(
        f"/workers/?cooperative_id={test_cooperative.id}",
        json={"name": "List Me", "phone": "0241112243"},
    ).json()
    auth_client.post(
        f"/attendance/?cooperative_id={test_cooperative.id}",
        json={"worker_id": worker["id"], "date": "2026-08-02", "shift": "full_day"},
    )
    res = auth_client.get(f"/attendance/?cooperative_id={test_cooperative.id}")
    assert res.status_code == 200
    assert len(res.json()) >= 1


def test_attendance_summary(auth_client, test_cooperative):
    """GET /attendance/summary returns aggregated data."""
    worker = auth_client.post(
        f"/workers/?cooperative_id={test_cooperative.id}",
        json={"name": "Sum Me", "phone": "0241112244"},
    ).json()
    auth_client.post(
        f"/attendance/?cooperative_id={test_cooperative.id}",
        json={"worker_id": worker["id"], "date": "2026-08-01", "shift": "morning", "hours_worked": 4.0},
    )
    auth_client.post(
        f"/attendance/?cooperative_id={test_cooperative.id}",
        json={"worker_id": worker["id"], "date": "2026-08-02", "shift": "afternoon", "hours_worked": 4.0},
    )
    res = auth_client.get(
        f"/attendance/summary?cooperative_id={test_cooperative.id}"
        f"&period_start=2026-08-01&period_end=2026-08-31"
    )
    assert res.status_code == 200
    assert len(res.json()) >= 1
    summary = next(s for s in res.json() if s["worker_id"] == worker["id"])
    assert summary["total_hours"] == 8.0
    assert summary["total_shifts"] == 2


def test_attendance_filter_by_worker(auth_client, test_cooperative):
    """GET /attendance?worker_id=N filters by worker."""
    w1 = auth_client.post(
        f"/workers/?cooperative_id={test_cooperative.id}",
        json={"name": "Filter A", "phone": "0241112245"},
    ).json()
    w2 = auth_client.post(
        f"/workers/?cooperative_id={test_cooperative.id}",
        json={"name": "Filter B", "phone": "0241112246"},
    ).json()
    auth_client.post(
        f"/attendance/?cooperative_id={test_cooperative.id}",
        json={"worker_id": w1["id"], "date": "2026-08-03", "shift": "morning"},
    )
    auth_client.post(
        f"/attendance/?cooperative_id={test_cooperative.id}",
        json={"worker_id": w2["id"], "date": "2026-08-03", "shift": "afternoon"},
    )
    res = auth_client.get(f"/attendance/?cooperative_id={test_cooperative.id}&worker_id={w1['id']}")
    assert res.status_code == 200
    assert all(r["worker_id"] == w1["id"] for r in res.json())


def test_log_attendance_rejects_cross_tenant_worker(
    auth_client, test_cooperative, another_cooperative
):
    foreign_worker = auth_client.post(
        f"/workers/?cooperative_id={another_cooperative.id}",
        json={"name": "Foreign Attendance", "phone": "0241112288"},
    ).json()

    res = auth_client.post(
        f"/attendance/?cooperative_id={test_cooperative.id}",
        json={
            "worker_id": foreign_worker["id"],
            "date": "2026-08-04",
            "shift": "morning",
        },
    )

    assert res.status_code == 404
    assert res.json()["detail"] == "Worker not found"


def test_log_attendance_rejects_cross_tenant_task(
    auth_client, test_cooperative, another_cooperative
):
    worker = auth_client.post(
        f"/workers/?cooperative_id={test_cooperative.id}",
        json={"name": "Local Attendance", "phone": "0241112287"},
    ).json()
    foreign_task = auth_client.post(
        f"/tasks/?cooperative_id={another_cooperative.id}",
        json={
            "title": "Foreign task",
            "task_type": "general",
            "scheduled_date": "2026-08-04",
        },
    ).json()

    res = auth_client.post(
        f"/attendance/?cooperative_id={test_cooperative.id}",
        json={
            "worker_id": worker["id"],
            "work_task_id": foreign_task["id"],
            "date": "2026-08-04",
            "shift": "morning",
        },
    )

    assert res.status_code == 404
    assert res.json()["detail"] == "Task not found"


def test_log_attendance_refused_on_cooperative(auth_client, db):
    from app.models.models import Cooperative

    coop = Cooperative(name="Member Coop Attendance", currency="GHS", organization_type="cooperative")
    db.add(coop)
    db.commit()
    res = auth_client.post(
        f"/attendance/?cooperative_id={coop.id}",
        json={"worker_id": 1, "date": "2026-08-01", "shift": "morning"},
    )
    assert res.status_code == 403
    assert "solo farm" in res.json()["detail"].lower()


def _worker(client, cooperative, phone):
    return client.post(
        f"/workers/?cooperative_id={cooperative.id}",
        json={"name": "Shift Worker", "phone": phone, "wage_rate": 50},
    ).json()


def _log(client, cooperative, worker, shift, **extra):
    return client.post(
        f"/attendance/?cooperative_id={cooperative.id}",
        json={"worker_id": worker["id"], "date": "2026-08-10", "shift": shift, **extra},
    )


@pytest.mark.parametrize(
    ("first", "second", "status"),
    [
        ("morning", "morning", 409),
        ("full_day", "morning", 409),
        ("afternoon", "full_day", 409),
        ("morning", "afternoon", 201),
    ],
)
def test_log_attendance_refuses_time_already_logged(
    auth_client, test_cooperative, first, second, status
):
    worker = _worker(auth_client, test_cooperative, "0241112401")
    assert _log(auth_client, test_cooperative, worker, first).status_code == 201
    assert _log(auth_client, test_cooperative, worker, second).status_code == status


def test_same_shift_is_fine_for_another_worker(auth_client, test_cooperative):
    for phone in ("0241112402", "0241112403"):
        worker = _worker(auth_client, test_cooperative, phone)
        assert _log(auth_client, test_cooperative, worker, "morning").status_code == 201


@pytest.mark.parametrize("hours", [-1, 24.5])
def test_log_attendance_rejects_impossible_hours(auth_client, test_cooperative, hours):
    worker = _worker(auth_client, test_cooperative, "0241112404")
    response = _log(
        auth_client, test_cooperative, worker, "morning", hours_worked=hours
    )
    assert response.status_code == 422


def test_hours_on_one_date_cannot_pass_24(auth_client, test_cooperative):
    worker = _worker(auth_client, test_cooperative, "0241112405")
    _log(auth_client, test_cooperative, worker, "morning", hours_worked=14)
    response = _log(auth_client, test_cooperative, worker, "afternoon", hours_worked=11)
    assert response.status_code == 422


def test_wrong_entry_can_be_removed_until_payroll_is_approved(
    auth_client, test_cooperative, another_cooperative
):
    worker = _worker(auth_client, test_cooperative, "0241112406")
    entry = _log(auth_client, test_cooperative, worker, "morning").json()
    url = f"/attendance/{entry['id']}?cooperative_id="
    assert auth_client.delete(f"{url}{another_cooperative.id}").status_code == 404
    assert auth_client.delete(f"{url}{test_cooperative.id}").status_code == 204

    entry = _log(auth_client, test_cooperative, worker, "full_day").json()
    approved = auth_client.post(
        f"/payroll/approve?cooperative_id={test_cooperative.id}",
        json={"period_start": "2026-08-01", "period_end": "2026-08-31"},
    )
    assert len(approved.json()) == 1
    response = auth_client.delete(
        f"/attendance/{entry['id']}?cooperative_id={test_cooperative.id}"
    )
    assert response.status_code == 409
