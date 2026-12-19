"""
INF4083 - Langages de programmation - Automne 2026
Devoir 2 : MapReduce

Questions traitées dans ce fichier :
    1. annotations de type (type hints) du code fourni + vérification statique ;
    2. deuxième exemple de l'article : l'index inversé ;
    3. annotations génériques : mapreducegoogle accepte les deux exemples ;
    4. expériences sur les gains du parallélisme (fonction experiences) ;
    5. reduce partiel dans chaque sous-processus (« combiner », section 4.3).

Utilisation :
    python mapreduce.py                       tests sur les petits textes
    python mapreduce.py experiences DOSSIER   expériences des questions 4 et 5
                                              (DOSSIER : est_republicain/1)
                                              durée : environ 10 à 20 min
    python mapreduce.py experiences DOSSIER 3 idem, chaque mesure répétée 3 fois

Vérification statique (question 1) :
    pip install mypy
    mypy --strict mapreduce.py

Le code du prof (notebook) est repris tel quel, avec des annotations. Les
écarts sont signalés par un commentaire « ÉCART ».
"""

from __future__ import annotations

import csv
import os
import re
import sys
import time
from collections import defaultdict
from collections.abc import Callable, Hashable, Iterable, Iterator
from functools import partial, reduce
from multiprocessing import Pool
from pathlib import Path
from typing import Any, Protocol, TypeVar


# ============================================================================
# QUESTIONS 1 ET 3 : TYPES GÉNÉRIQUES
# ============================================================================
#
# Question 1 : au départ, mapreducegoogle pouvait être annotée pour le seul
# comptage de mots (données tuple[int, str], clés str, valeurs int).
# Question 3 : pour qu'elle accepte aussi l'index inversé (valeurs list[int]),
# on la rend GÉNÉRIQUE avec des variables de type :


class Comparable(Protocol):
    """Type qu'on peut trier : group_by_key appelle sorted() sur les valeurs."""

    def __lt__(self, other: Any, /) -> bool: ...


D = TypeVar("D")                       # une donnée en entrée de l'étape map
K = TypeVar("K", bound=Hashable)       # une clé (sert de clé de dictionnaire)
V = TypeVar("V", bound=Comparable)     # une valeur (doit pouvoir être triée)
A = TypeVar("A")                       # entrée d'une fonction quelconque
B = TypeVar("B")                       # sortie d'une fonction quelconque


# ============================================================================
# FRAMEWORK SÉQUENTIEL (code du notebook, annoté)
# ============================================================================


def flatten(listes: Iterable[Iterable[A]]) -> list[A]:
    """
    Entrée: [[(a, 1), (b, 2)], [(a, 4), (b, 0)]]
    Sortie: [(a, 1), (b, 2), (a, 4), (b, 0)]
    """
    return [v for l in listes for v in l]


def group_by_key(tuples: Iterable[tuple[K, V]]) -> list[tuple[K, list[V]]]:
    """
    Entrée: [(a, 1), (b, 2), (a, 4), (b, 0)]
    Sortie: [(a,[1, 4]), (b,[0, 2])]
    """
    grouped: defaultdict[K, list[V]] = defaultdict(list)
    for i, l in tuples:
        grouped[i].append(l)
    # sorted: les résultats intermédiaires sont triés par clés croissantes
    return [(k, sorted(grouped[k])) for k in grouped]


def mapreducegoogle(
    data: Iterable[D],
    f_map: Callable[[D], list[tuple[K, V]]],
    f_red: Callable[[V, V], V],
) -> list[tuple[K, V]]:
    """Fonction map-reduce qui combine les 3 étapes avec f_map et f_red."""
    etape1 = map(f_map, data)  # applique map avec f_map
    etape2_1 = flatten(etape1)  # combine les listes
    etape2_2 = group_by_key(etape2_1)  # groupe par clé
    etape3 = map(lambda t: (t[0], reduce(f_red, t[1])), etape2_2)  # reduce
    return list(etape3)


# ============================================================================
# EXEMPLE 1 : COMPTAGE DE MOTS (code du notebook, annoté)
# ============================================================================

# Expression régulière du notebook : une suite de lettres, sans ponctuation.
_MOT_RE = re.compile(r"[A-Za-zÇçééà]+")


def f_map(p: tuple[int, str]) -> list[tuple[str, int]]:
    """(id, texte) -> une paire (mot, 1) pour chaque mot du texte."""
    texte = p[1]
    return [(m.lower(), 1) for m in _MOT_RE.findall(texte)]


def f_red(a: int, b: int) -> int:
    """Ajoute deux valeurs."""
    return a + b


def f_red2(t: tuple[str, list[int]]) -> tuple[str, int]:
    """Version de l'étape 3 utilisable par para_map (pas de lambda)."""
    return (t[0], reduce(lambda a, b: a + b, t[1]))


def f_map_fichiers(fname: str) -> list[tuple[str, int]]:
    """Comme f_map, mais la donnée est un nom de fichier qu'on ouvre ici."""
    # ÉCART : encoding="latin-1" ajouté. Sous Windows, open() sans encodage
    # utilise cp1252, qui plante sur certains octets des fichiers du corpus.
    # latin-1 accepte tous les octets, et comme la regex ne garde que les
    # lettres A-Z / a-z, le résultat est le même qu'en UTF-8.
    with open(fname, "r", encoding="latin-1") as f:
        texte = f.read()
        motRE = re.compile(r"[A-Za-z]+")
        return [(m.lower(), 1) for m in motRE.findall(texte)]


# ============================================================================
# QUESTION 2 : INDEX INVERSÉ
# ============================================================================
#
# Pour chaque mot, la liste triée des identifiants des textes où il apparaît.
#   map    : (id, texte) -> une paire (mot, [id]) par mot DISTINCT du texte
#            (un mot répété dans un texte ne doit donner l'id qu'une fois)
#   shuffle: (mot, [[id1], [id2], ...])  (group_by_key trie les listes)
#   reduce : concaténation des listes -> (mot, [id1, id2, ...])
# Les valeurs sont des listes (et non des entiers) parce que reduce combine
# deux valeurs du même type : f_red(list[int], list[int]) -> list[int].


def f_map_index(p: tuple[int, str]) -> list[tuple[str, list[int]]]:
    """(id, texte) -> (mot, [id]) pour chaque mot distinct du texte."""
    identifiant, texte = p
    # dict.fromkeys enlève les doublons en gardant l'ordre d'apparition
    mots = dict.fromkeys(m.lower() for m in _MOT_RE.findall(texte))
    return [(m, [identifiant]) for m in mots]


def f_red_index(a: list[int], b: list[int]) -> list[int]:
    """Concatène deux listes d'identifiants."""
    return a + b


def f_red2_index(t: tuple[str, list[list[int]]]) -> tuple[str, list[int]]:
    """Version de l'étape 3 de l'index inversé utilisable par para_map."""
    return (t[0], reduce(f_red_index, t[1]))


# ============================================================================
# FRAMEWORK PARALLÈLE (code du notebook, annoté)
# ============================================================================


def para_map(
    func: Callable[[A], B],
    data: Iterable[A],
    processes: int = 1,
    chunksize: int = 1,
) -> Iterator[B]:
    """map parallèle
    func: la fonction (doit être définie au plus haut niveau d'un fichier py,
          pas un lambda ni une fonction définie dans une autre fonction)
    data: les données (liste ou itérable)
    processes: nombre de process parallèles (1 = séquentiel)
    chunksize: nombre de données envoyées ensemble à un sous-processus
    """
    # ÉCART : chunksize devient un paramètre (le notebook fixe chunksize=1,
    # qui reste la valeur par défaut). Avec chunksize=1, le reduce envoie
    # chaque mot séparément à un sous-processus ; c'est un paramètre qui
    # affecte le temps de calcul (question 4, expérience D).
    with Pool(processes) as pool:
        yield from (pool.imap_unordered(func, data, chunksize=chunksize))


def mapreducepara(
    data: Iterable[D],
    f_map: Callable[[D], list[tuple[K, V]]],
    f_red2: Callable[[tuple[K, list[V]]], tuple[K, V]],
    numprocesses: int = 1,
    chunksize_reduce: int = 1,
) -> Iterator[tuple[K, V]]:
    """MapReduce parallèle (notebook). Retourne un GÉNÉRATEUR : le reduce
    n'est exécuté que lorsqu'on parcourt le résultat (list(...))."""
    etape1 = para_map(f_map, data, numprocesses)  # applique map avec f_map
    etape2_1 = flatten(etape1)  # combine les listes
    etape2_2 = group_by_key(etape2_1)  # groupe par clé
    return para_map(f_red2, etape2_2, numprocesses,
                    chunksize_reduce)  # applique reduce


# ============================================================================
# QUESTION 5 : REDUCE PARTIEL DANS CHAQUE SOUS-PROCESSUS (« COMBINER »)
# ============================================================================
#
# Section 4.3 de l'article : au lieu d'envoyer toutes les paires (mot, 1) au
# processus principal, chaque sous-processus regroupe et réduit d'abord ses
# propres paires. Pour un fichier, ~300 000 paires (mot, 1) deviennent
# quelques milliers de paires (mot, n) : beaucoup moins de données à
# transférer entre processus et à regrouper dans le shuffle.
#
# Comme f_red est la même opération (associative) que le reduce final, le
# résultat ne change pas.


def map_avec_combiner(
    f_map: Callable[[D], list[tuple[K, V]]],
    f_red: Callable[[V, V], V],
    x: D,
) -> list[tuple[K, V]]:
    """Étape map + reduce partiel, exécutée dans un sous-processus."""
    return [(k, reduce(f_red, vs)) for k, vs in group_by_key(f_map(x))]


def mapreducepara_combiner(
    data: Iterable[D],
    f_map: Callable[[D], list[tuple[K, V]]],
    f_red: Callable[[V, V], V],
    f_red2: Callable[[tuple[K, list[V]]], tuple[K, V]],
    numprocesses: int = 1,
    chunksize_reduce: int = 1,
) -> Iterator[tuple[K, V]]:
    """Comme mapreducepara, avec le reduce partiel dans l'étape map.

    partial(map_avec_combiner, f_map, f_red) fixe les deux premiers
    arguments ; contrairement à un lambda, un partial de fonctions définies
    au plus haut niveau peut être envoyé aux sous-processus.
    """
    worker: Callable[[D], list[tuple[K, V]]] = partial(
        map_avec_combiner, f_map, f_red
    )
    etape1 = para_map(worker, data, numprocesses)
    etape2_1 = flatten(etape1)
    etape2_2 = group_by_key(etape2_1)
    return para_map(f_red2, etape2_2, numprocesses, chunksize_reduce)


# ============================================================================
# QUESTION 4 (ET 5) : EXPÉRIENCES
# ============================================================================


def lister_fichiers(racine: str) -> list[str]:
    """Tous les fichiers .xml du corpus, triés (ordre reproductible)."""
    return sorted(str(p) for p in Path(racine).rglob("*.xml") if p.is_file())


def chronometrer(calcul: Callable[[], object], repetitions: int) -> float:
    """Meilleur temps (en secondes) sur 'repetitions' exécutions."""
    meilleur = float("inf")
    for _ in range(repetitions):
        debut = time.perf_counter()
        calcul()
        meilleur = min(meilleur, time.perf_counter() - debut)
    return meilleur


def _sequentiel(fichiers: list[str]) -> list[tuple[str, int]]:
    return mapreducegoogle(fichiers, f_map_fichiers, f_red)


def _parallele(fichiers: list[str], p: int,
               chunk: int = 1) -> list[tuple[str, int]]:
    # list(...) : force l'exécution du reduce (voir la remarque plus bas)
    return list(mapreducepara(fichiers, f_map_fichiers, f_red2, p, chunk))


def _combiner(fichiers: list[str], p: int,
              chunk: int = 1) -> list[tuple[str, int]]:
    return list(mapreducepara_combiner(fichiers, f_map_fichiers, f_red,
                                       f_red2, p, chunk))


Ligne = dict[str, object]


def _mesurer_config(
    experience: str,
    fichiers: list[str],
    processus: list[int],
    repetitions: int,
    resultats: list[Ligne],
    chunks: list[int] | None = None,
) -> None:
    """Mesure séquentiel, parallèle et parallèle+combiner pour une config."""
    taille_mo = sum(os.path.getsize(f) for f in fichiers) / 1e6
    t_seq = chronometrer(lambda: _sequentiel(fichiers), repetitions)
    configs = [(p, c) for p in processus for c in (chunks or [1])]
    for p, c in configs:
        t_par = chronometrer(lambda: _parallele(fichiers, p, c), repetitions)
        t_comb = chronometrer(lambda: _combiner(fichiers, p, c), repetitions)
        ligne: Ligne = {
            "experience": experience,
            "nb_fichiers": len(fichiers),
            "taille_mo": round(taille_mo, 1),
            "processus": p,
            "chunksize_reduce": c,
            "t_sequentiel": round(t_seq, 3),
            "t_parallele": round(t_par, 3),
            "t_combiner": round(t_comb, 3),
            "acc_parallele": round(t_seq / t_par, 2),
            "acc_combiner": round(t_seq / t_comb, 2),
        }
        resultats.append(ligne)
        print(ligne, flush=True)


def experiences(racine: str, repetitions: int = 1) -> None:
    """Expériences des questions 4 et 5. Écrit resultats.csv et 4 graphiques.

    Remarque : dans le notebook, le temps de mapreducepara est mesuré sans
    parcourir son résultat. Comme c'est un générateur, le reduce n'est alors
    jamais exécuté et le temps parallèle est sous-estimé. Ici, on force
    l'exécution complète avec list(...).
    """
    fichiers = lister_fichiers(racine)
    if not fichiers:
        sys.exit(f"Aucun fichier .xml trouvé dans {racine!r}")
    coeurs = os.cpu_count() or 1
    print(f"{len(fichiers)} fichiers, {coeurs} cœurs", flush=True)

    # Vérification : les trois versions donnent le même résultat.
    echantillon = fichiers[:5]
    attendu = sorted(_sequentiel(echantillon))
    assert sorted(_parallele(echantillon, 2)) == attendu
    assert sorted(_combiner(echantillon, 2)) == attendu

    resultats: list[Ligne] = []
    # 50 fichiers comme dans le notebook. Sans combiner, toutes les paires
    # (mot, 1) sont en mémoire en même temps : environ 1,5 Go pour 50
    # fichiers du corpus. Ne pas trop augmenter ces nombres.
    n_base = min(50, len(fichiers))

    # A. Nombre de processus (nombre de fichiers fixe)
    liste_p = sorted({1, 2, 4, 8, coeurs} & set(range(1, 2 * coeurs + 1)))
    print("\n--- A. nombre de processus ---", flush=True)
    _mesurer_config("processus", fichiers[:n_base], liste_p, repetitions,
                    resultats)

    # B. Nombre de fichiers (nombre de processus = nombre de cœurs)
    print("\n--- B. nombre de fichiers ---", flush=True)
    for n in [10, 20, 30, 40, 50]:
        if n <= len(fichiers):
            _mesurer_config("nb_fichiers", fichiers[:n], [coeurs],
                            repetitions, resultats)

    # C. Taille des fichiers (20 petits, 20 moyens, 20 gros)
    print("\n--- C. taille des fichiers ---", flush=True)
    par_taille = sorted(fichiers, key=os.path.getsize)
    k = min(20, len(par_taille) // 3)
    if k > 0:
        milieu = len(par_taille) // 2 - k // 2
        for groupe in (par_taille[:k], par_taille[milieu:milieu + k],
                       par_taille[-k:]):
            _mesurer_config("taille", groupe, [coeurs], repetitions,
                            resultats)

    # D. chunksize du reduce (nombre de mots envoyés ensemble)
    print("\n--- D. chunksize du reduce ---", flush=True)
    _mesurer_config("chunksize", fichiers[:n_base], [coeurs], repetitions,
                    resultats, [1, 10, 100, 1000, 10000])

    with open("resultats.csv", "w", newline="", encoding="utf-8") as f:
        ecrivain = csv.DictWriter(f, fieldnames=list(resultats[0]))
        ecrivain.writeheader()
        ecrivain.writerows(resultats)
    print("\nRésultats écrits dans resultats.csv", flush=True)
    tracer_graphiques(resultats)


def tracer_graphiques(resultats: list[Ligne]) -> None:
    """Trois graphiques PNG pour le rapport (nécessite matplotlib)."""
    try:
        import matplotlib
        matplotlib.use("Agg")
        import matplotlib.pyplot as plt
    except ImportError:
        print("matplotlib absent : pip install matplotlib (graphiques ignorés)")
        return

    def colonne(exp: str, nom: str) -> list[float]:
        return [float(str(r[nom])) for r in resultats if r["experience"] == exp]

    # A. Temps et accélération selon le nombre de processus
    p = colonne("processus", "processus")
    if p:
        fig, (ax1, ax2) = plt.subplots(1, 2, figsize=(10, 4))
        ax1.plot(p, colonne("processus", "t_sequentiel"), "k--",
                 label="séquentiel")
        ax1.plot(p, colonne("processus", "t_parallele"), "o-",
                 label="parallèle")
        ax1.plot(p, colonne("processus", "t_combiner"), "s-",
                 label="parallèle + combiner")
        ax1.set_xlabel("nombre de processus")
        ax1.set_ylabel("temps (s)")
        ax1.set_title("Temps de calcul")
        ax1.legend()
        ax2.plot(p, colonne("processus", "acc_parallele"), "o-",
                 label="parallèle")
        ax2.plot(p, colonne("processus", "acc_combiner"), "s-",
                 label="parallèle + combiner")
        ax2.axhline(1, color="gray", linewidth=0.8)
        ax2.set_xlabel("nombre de processus")
        ax2.set_ylabel("accélération (t_séquentiel / t)")
        ax2.set_title("Accélération")
        ax2.legend()
        fig.tight_layout()
        fig.savefig("graphique_processus.png", dpi=150)
        plt.close(fig)

    # B., C. et D. Temps selon le nombre de fichiers, la taille, chunksize
    for exp, x_nom, x_titre, fichier in [
        ("chunksize", "chunksize_reduce", "chunksize du reduce (échelle log)",
         "graphique_chunksize.png"),
        ("nb_fichiers", "nb_fichiers", "nombre de fichiers",
         "graphique_nb_fichiers.png"),
        ("taille", "taille_mo", "taille totale des fichiers (Mo)",
         "graphique_taille.png"),
    ]:
        x = colonne(exp, x_nom)
        if not x:
            continue
        fig, ax = plt.subplots(figsize=(6, 4))
        ax.plot(x, colonne(exp, "t_sequentiel"), "k--", label="séquentiel")
        ax.plot(x, colonne(exp, "t_parallele"), "o-", label="parallèle")
        ax.plot(x, colonne(exp, "t_combiner"), "s-",
                label="parallèle + combiner")
        if exp == "chunksize":
            ax.set_xscale("log")
        ax.set_xlabel(x_titre)
        ax.set_ylabel("temps (s)")
        ax.legend()
        fig.tight_layout()
        fig.savefig(fichier, dpi=150)
        plt.close(fig)
    print("Graphiques : graphique_processus.png, graphique_nb_fichiers.png, "
          "graphique_taille.png, graphique_chunksize.png")


# ============================================================================
# TESTS (petits textes du notebook)
# ============================================================================


def tests() -> None:
    textes = [(1, "Que le temps passe vite!"),
              (2, "Passe moi le sel stp."),
              (3, "Je passe le temps..."),
              (4, "Ça passe ou ça casse!")]

    # Exemple 1 : comptage de mots
    compte = mapreducegoogle(textes, f_map, f_red)
    print("Comptage de mots :", compte)
    assert dict(compte) == {"que": 1, "le": 3, "temps": 2, "passe": 4,
                            "vite": 1, "moi": 1, "sel": 1, "stp": 1,
                            "je": 1, "ça": 2, "ou": 1, "casse": 1}
    assert sorted(mapreducepara(textes, f_map, f_red2, 2)) == sorted(compte)
    assert sorted(mapreducepara_combiner(textes, f_map, f_red, f_red2, 2)) \
        == sorted(compte)

    # Question 2 : index inversé
    index = mapreducegoogle(textes, f_map_index, f_red_index)
    print("Index inversé    :", index)
    attendu = {"que": [1], "le": [1, 2, 3], "temps": [1, 3],
               "passe": [1, 2, 3, 4], "vite": [1], "moi": [2], "sel": [2],
               "stp": [2], "je": [3], "ça": [4], "ou": [4], "casse": [4]}
    assert dict(index) == attendu
    assert sorted(mapreducepara(textes, f_map_index, f_red2_index, 2)) \
        == sorted(index)
    assert sorted(mapreducepara_combiner(textes, f_map_index, f_red_index,
                                         f_red2_index, 2)) == sorted(index)
    print("Tous les tests passent.")


if __name__ == "__main__":
    # Obligatoire avec multiprocessing sous Windows : chaque sous-processus
    # réimporte ce fichier, et ce bloc ne doit s'exécuter que dans le
    # processus principal.
    if len(sys.argv) >= 3 and sys.argv[1] == "experiences":
        rep = int(sys.argv[3]) if len(sys.argv) >= 4 else 1
        experiences(sys.argv[2], rep)
    else:
        tests()
