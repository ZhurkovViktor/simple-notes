import pytest
from httpx import AsyncClient
from pydantic import ValidationError
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.database.models import Note, NoteHistory, User
from app.schemas.notes import NoteCreate
from app.unit_of_work import UnitOfWork


pytestmark = pytest.mark.asyncio


async def register_user(
    client: AsyncClient,
    email: str,
    password: str = "qwerty123",
) -> None:
    response = await client.post(
        "/api/v1/auth/register",
        json={"email": email, "password": password},
    )
    assert response.status_code == 201


async def login_user(
    client: AsyncClient,
    email: str,
    password: str = "qwerty123",
) -> str:
    response = await client.post(
        "/api/v1/auth/token",
        data={"username": email, "password": password},
    )
    assert response.status_code == 200
    return response.json()["access_token"]


async def test_health_check(client: AsyncClient) -> None:
    response = await client.get("/health")

    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


async def test_note_create_rejects_empty_title() -> None:
    with pytest.raises(ValidationError):
        NoteCreate(title="", content="Content")


async def test_user_cannot_access_another_users_note(client: AsyncClient) -> None:
    await register_user(client, "user-a@example.com")
    await register_user(client, "user-b@example.com")
    user_a_token = await login_user(client, "user-a@example.com")
    user_b_token = await login_user(client, "user-b@example.com")

    create_response = await client.post(
        "/api/v1/notes",
        json={"title": "Private", "content": "Only user A"},
        headers={"Authorization": f"Bearer {user_a_token}"},
    )
    assert create_response.status_code == 201
    note_id = create_response.json()["id"]

    response = await client.get(
        f"/api/v1/notes/{note_id}",
        headers={"Authorization": f"Bearer {user_b_token}"},
    )

    assert response.status_code == 404
    assert response.json() == {"detail": "Note not found"}


async def test_search_notes_by_title(client: AsyncClient) -> None:
    await register_user(client, "search-title@example.com")
    token = await login_user(client, "search-title@example.com")
    headers = {"Authorization": f"Bearer {token}"}

    first_response = await client.post(
        "/api/v1/notes",
        json={
            "title": "Python Notes",
            "content": "Backend practice",
        },
        headers=headers,
    )
    second_response = await client.post(
        "/api/v1/notes",
        json={
            "title": "Docker Guide",
            "content": "Containers and images",
        },
        headers=headers,
    )

    assert first_response.status_code == 201
    assert second_response.status_code == 201

    response = await client.get(
        "/api/v1/notes/search",
        params={"query": "python"},
        headers=headers,
    )

    assert response.status_code == 200

    notes = response.json()

    assert len(notes) == 1
    assert notes[0]["title"] == "Python Notes"


async def test_search_notes_by_content(client: AsyncClient) -> None:
    await register_user(client, "search-content@example.com")
    token = await login_user(client, "search-content@example.com")
    headers = {"Authorization": f"Bearer {token}"}

    first_response = await client.post(
        "/api/v1/notes",
        json={
            "title": "Backend",
            "content": "Learning FastAPI and SQLAlchemy",
        },
        headers=headers,
    )
    second_response = await client.post(
        "/api/v1/notes",
        json={
            "title": "Frontend",
            "content": "Learning JavaScript",
        },
        headers=headers,
    )

    assert first_response.status_code == 201
    assert second_response.status_code == 201

    response = await client.get(
        "/api/v1/notes/search",
        params={"query": "sqlalchemy"},
        headers=headers,
    )

    assert response.status_code == 200

    notes = response.json()

    assert len(notes) == 1
    assert notes[0]["title"] == "Backend"
    assert notes[0]["content"] == "Learning FastAPI and SQLAlchemy"


async def test_search_notes_returns_empty_list(client: AsyncClient) -> None:
    await register_user(client, "search-empty@example.com")
    token = await login_user(client, "search-empty@example.com")
    headers = {"Authorization": f"Bearer {token}"}

    create_response = await client.post(
        "/api/v1/notes",
        json={
            "title": "Shopping",
            "content": "Buy milk",
        },
        headers=headers,
    )
    assert create_response.status_code == 201

    response = await client.get(
        "/api/v1/notes/search",
        params={"query": "python"},
        headers=headers,
    )

    assert response.status_code == 200
    assert response.json() == []


async def test_search_notes_only_returns_current_users_notes(
    client: AsyncClient,
) -> None:
    await register_user(client, "search-owner-a@example.com")
    await register_user(client, "search-owner-b@example.com")

    user_a_token = await login_user(client, "search-owner-a@example.com")
    user_b_token = await login_user(client, "search-owner-b@example.com")

    user_a_headers = {"Authorization": f"Bearer {user_a_token}"}
    user_b_headers = {"Authorization": f"Bearer {user_b_token}"}

    user_a_note_response = await client.post(
        "/api/v1/notes",
        json={
            "title": "Private Python note",
            "content": "Belongs to user A",
        },
        headers=user_a_headers,
    )
    user_b_note_response = await client.post(
        "/api/v1/notes",
        json={
            "title": "Private Python note",
            "content": "Belongs to user B",
        },
        headers=user_b_headers,
    )

    assert user_a_note_response.status_code == 201
    assert user_b_note_response.status_code == 201

    user_a_note_id = user_a_note_response.json()["id"]

    response = await client.get(
        "/api/v1/notes/search",
        params={"query": "python"},
        headers=user_a_headers,
    )

    assert response.status_code == 200

    notes = response.json()

    assert len(notes) == 1
    assert notes[0]["id"] == user_a_note_id
    assert notes[0]["content"] == "Belongs to user A"


async def test_search_notes_supports_limit_and_offset(
    client: AsyncClient,
) -> None:
    await register_user(client, "search-pagination@example.com")
    token = await login_user(client, "search-pagination@example.com")
    headers = {"Authorization": f"Bearer {token}"}

    first_response = await client.post(
        "/api/v1/notes",
        json={"title": "Python 1", "content": "Content"},
        headers=headers,
    )
    second_response = await client.post(
        "/api/v1/notes",
        json={"title": "Python 2", "content": "Content"},
        headers=headers,
    )
    third_response = await client.post(
        "/api/v1/notes",
        json={"title": "Python 3", "content": "Content"},
        headers=headers,
    )

    assert first_response.status_code == 201
    assert second_response.status_code == 201
    assert third_response.status_code == 201

    response = await client.get(
        "/api/v1/notes/search",
        params={
            "query": "python",
            "limit": 1,
            "offset": 1,
        },
        headers=headers,
    )

    assert response.status_code == 200
    assert [note["title"] for note in response.json()] == ["Python 2"]


async def test_search_notes_rejects_whitespace_query(
    client: AsyncClient,
) -> None:
    await register_user(client, "search-whitespace@example.com")
    token = await login_user(client, "search-whitespace@example.com")
    headers = {"Authorization": f"Bearer {token}"}

    response = await client.get(
        "/api/v1/notes/search",
        params={"query": "   "},
        headers=headers,
    )

    assert response.status_code == 422


async def test_login_with_wrong_password_returns_401(client: AsyncClient) -> None:
    await register_user(client, "wrong-password@example.com")

    response = await client.post(
        "/api/v1/auth/token",
        data={"username": "wrong-password@example.com", "password": "wrong"},
    )

    assert response.status_code == 401
    assert response.json() == {"detail": "Incorrect email or password"}


async def test_unit_of_work_rolls_back_on_error(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    async with session_factory() as session:
        user = User(
            email="rollback@example.com",
            password_hash="hash",
        )
        note = Note(
            owner=user,
            title="Before",
            content="Original",
        )
        session.add_all([user, note])
        await session.commit()
        await session.refresh(note)
        note_id = note.id

        with pytest.raises(RuntimeError):
            async with UnitOfWork(session) as uow:
                stored_note = await uow.notes.get_by_id_and_owner(note_id, user.id)
                assert stored_note is not None
                stored_note.title = "After"
                await uow.notes.add_history(
                    NoteHistory(
                        note_id=note_id,
                        old_title="Before",
                        old_content="Original",
                        new_title="After",
                        new_content="Original",
                    ),
                )
                raise RuntimeError("force rollback")

        await session.refresh(note)
        history = await session.execute(
            select(NoteHistory).where(NoteHistory.note_id == note_id),
        )

        assert note.title == "Before"
        assert history.scalars().all() == []
