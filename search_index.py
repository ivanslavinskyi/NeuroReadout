"""Transactional FTS migration. The caller owns schema versioning and commit."""

SEARCH_COLUMNS = ('original_title', 'generated_title', 'abstract', 'summary', 'keywords', 'authors', 'journal')
# Titles carry the strongest evidence; keywords and the concise summary follow.
# Keep this order coupled to SEARCH_COLUMNS and evaluate changes on real queries.
SEARCH_WEIGHTS = (8.0, 8.0, 1.0, 2.0, 4.0, 1.0, 1.0)


def migrate_search_index(connection):
    """Replace the old combined-title index inside the caller's transaction.

    Article rows are untouched. Repeating this function produces the same index;
    normal startup must not call it, and failures must roll back the transaction.
    """
    for name in ('articles_ai', 'articles_ad', 'articles_au'):
        connection.exec_driver_sql(f'DROP TRIGGER IF EXISTS {name}')
    connection.exec_driver_sql('DROP TABLE IF EXISTS articles_fts')
    connection.exec_driver_sql('DROP VIEW IF EXISTS article_search_content')
    connection.exec_driver_sql("""CREATE VIEW article_search_content AS SELECT id,
        coalesce(title,'') AS original_title,
        coalesce(json_extract(ai_content,'$.title'),'') AS generated_title,
        coalesce(abstract,'') AS abstract, coalesce(summary,'') AS summary,
        coalesce(keywords,'') AS keywords, coalesce(authors,'') AS authors,
        coalesce(journal,'') AS journal FROM articles""")
    columns = ','.join(SEARCH_COLUMNS)
    connection.exec_driver_sql(f"""CREATE VIRTUAL TABLE articles_fts USING fts5(
        {columns}, content='article_search_content', content_rowid='id',
        tokenize='unicode61')""")

    def values(prefix):
        return ','.join((f"coalesce({prefix}.title,'')",
            f"coalesce(json_extract({prefix}.ai_content,'$.title'),'')",
            *(f"coalesce({prefix}.{field},'')" for field in SEARCH_COLUMNS[2:])))

    insert = f'INSERT INTO articles_fts(rowid,{columns}) VALUES(new.id,{values("new")});'
    remove = f"INSERT INTO articles_fts(articles_fts,rowid,{columns}) VALUES('delete',old.id,{values('old')});"
    connection.exec_driver_sql(f'CREATE TRIGGER articles_ai AFTER INSERT ON articles BEGIN {insert} END')
    connection.exec_driver_sql(f'CREATE TRIGGER articles_ad AFTER DELETE ON articles BEGIN {remove} END')
    connection.exec_driver_sql(f'''CREATE TRIGGER articles_au
        AFTER UPDATE OF title,ai_content,abstract,summary,keywords,authors,journal ON articles
        BEGIN {remove} {insert} END''')
    connection.exec_driver_sql("INSERT INTO articles_fts(articles_fts) VALUES('rebuild')")
