import pytest

from travel_guide.ingest.models import Article

pytestmark = pytest.mark.db


def test_article_fields_are_the_articles_columns(conn):
    columns = {
        row[0]
        for row in conn.execute(
            "SELECT column_name FROM information_schema.columns WHERE table_name = 'articles'"
        )
    }
    assert set(Article.model_fields) - {"sections"} == columns - {"id"}
