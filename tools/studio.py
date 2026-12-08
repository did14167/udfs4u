

import base64
import cmath
from datetime import datetime
import http.server
import io
import json
import math
import os
import random
import re
import socketserver
import subprocess
import sys
import urllib.parse
import webbrowser
import zipfile

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, BASE_DIR)

try:
    from classpad_encoder import CONVERSION_TABLE
except ImportError:
    print("ERROR: classpad_encoder.py must be in the same folder as studio.py.")
    sys.exit(1)

try:
    import sympy as sp
    from sympy.parsing.sympy_parser import (
        parse_expr,
        standard_transformations,
        implicit_multiplication_application,
        convert_xor,
    )
    HAS_SYMPY = True
    SYMPY_TRANSFORMS = standard_transformations + (
        implicit_multiplication_application,
        convert_xor,
    )
except ImportError:
    HAS_SYMPY = False


def detect_repo_paths():
    candidates = [BASE_DIR, os.path.dirname(BASE_DIR)]
    for c in candidates:
        if os.path.isdir(os.path.join(c, "udfs")):
            return c, os.path.join(c, "udfs")
    for c in candidates:
        if os.path.isdir(os.path.join(c, ".git")):
            return c, os.path.join(c, "udfs")
    return BASE_DIR, os.path.join(BASE_DIR, "workspace")


REPO_ROOT, UDFS_DIR = detect_repo_paths()
TOOLS_LIBRARY_DIR = os.path.join(BASE_DIR, "library")
TOOLS_LIB_PREFIX = "@tools_lib/"
PORT = 8765

TO_UTF8_STEPS = sorted(CONVERSION_TABLE.items())
FROM_UTF8_STEPS = sorted([(v, k) for k, v in CONVERSION_TABLE.items()], reverse=True)

LAST_GIT_SYNC = {"ok": True, "message": "Not a git repo", "ran_at": ""}


# ==============================================================================
# GIT HELPERS
# ==============================================================================

def is_git_repo() -> bool:
    return os.path.isdir(os.path.join(REPO_ROOT, ".git"))


def run_git(args: list, timeout: int = 30):
    return subprocess.run(
        ["git"] + args, cwd=REPO_ROOT, capture_output=True,
        text=True, encoding="utf-8", errors="replace", timeout=timeout,
    )


def git_user_name() -> str:
    if not is_git_repo():
        return ""
    try:
        return run_git(["config", "user.name"]).stdout.strip()
    except Exception:
        return ""


def git_status_info() -> dict:
    if not is_git_repo():
        return {"is_git_repo": False, "branch": "", "user_name": "", "dirty_files": [], "ahead": 0, "last_sync": LAST_GIT_SYNC}
    branch, dirty_files, ahead = "", [], 0
    try:
        branch = run_git(["rev-parse", "--abbrev-ref", "HEAD"]).stdout.strip()
        rs = run_git(["status", "--porcelain"])
        dirty_files = [l.strip() for l in rs.stdout.splitlines() if l.strip()]
        ra = run_git(["rev-list", "--count", "@{u}..HEAD"])
        if ra.returncode == 0 and ra.stdout.strip().isdigit():
            ahead = int(ra.stdout.strip())
    except Exception:
        pass
    return {"is_git_repo": True, "branch": branch or "main", "user_name": git_user_name(), "dirty_files": dirty_files, "ahead": ahead, "last_sync": LAST_GIT_SYNC}


def git_pull() -> dict:
    global LAST_GIT_SYNC
    if not is_git_repo():
        return {"ok": False, "error": f"No .git folder found at {REPO_ROOT}"}
    try:
        r = run_git(["pull", "--rebase", "--autostash"])
        msg = (r.stdout + "\n" + r.stderr).strip() or "Pulled."
        ok = r.returncode == 0
        LAST_GIT_SYNC = {"ok": ok, "message": msg, "ran_at": datetime.now().strftime("%H:%M:%S")}
        return {"ok": ok, "message": msg, "status": git_status_info()}
    except Exception as e:
        LAST_GIT_SYNC = {"ok": False, "message": str(e), "ran_at": datetime.now().strftime("%H:%M:%S")}
        return {"ok": False, "error": str(e), "status": git_status_info()}


def git_push(commit_msg: str = "") -> dict:
    global LAST_GIT_SYNC
    if not is_git_repo():
        return {"ok": False, "error": f"No .git folder found at {REPO_ROOT}"}
    msg = (commit_msg or "").strip() or f"IDE update ({datetime.now().strftime('%Y-%m-%d %H:%M')})"
    try:
        ra = run_git(["add", "-A"])
        if ra.returncode != 0:
            return {"ok": False, "error": ra.stderr.strip() or ra.stdout.strip()}
        rd = run_git(["diff", "--cached", "--quiet"])
        committed = False
        if rd.returncode != 0:
            rc = run_git(["commit", "-m", msg])
            if rc.returncode != 0:
                return {"ok": False, "error": rc.stderr.strip() or rc.stdout.strip()}
            committed = True
        rpull = run_git(["pull", "--rebase", "--autostash"])
        if rpull.returncode != 0:
            return {"ok": False, "error": "Pull before push failed:\n" + (rpull.stderr or rpull.stdout)}
        rpush = run_git(["push"])
        out_msg = (rpush.stdout + "\n" + rpush.stderr).strip()
        if rpush.returncode != 0:
            return {"ok": False, "error": out_msg or "git push failed."}
        summary = ("Committed & pushed cleanly!" if committed else "Pushed existing commits!") + (f"\n{out_msg}" if out_msg else "")
        LAST_GIT_SYNC = {"ok": True, "message": summary, "ran_at": datetime.now().strftime("%H:%M:%S")}
        return {"ok": True, "message": summary, "status": git_status_info()}
    except Exception as e:
        return {"ok": False, "error": str(e), "status": git_status_info()}


# ==============================================================================
# OFFICIAL FX-CP400 CATALOG + SNIPPETS
# ==============================================================================

CASIO_CATALOG = [
    {"id": "sym_assign", "name": "⇒", "insert": "⇒", "cat": "Symbols", "snip": "\\ass", "syntax": "expr ⇒ var", "desc": "Assign value/expression to variable"},
    {"id": "sym_int", "name": "∫(", "insert": "∫(", "cat": "Symbols", "snip": "\\int", "syntax": "∫(expr, var [, low, high])", "desc": "Indefinite or definite integral"},
    {"id": "sym_sigma", "name": "Σ(", "insert": "Σ(", "cat": "Symbols", "snip": "\\sig", "syntax": "Σ(expr, var, start, end)", "desc": "Summation notation"},
    {"id": "sym_prod", "name": "Π(", "insert": "Π(", "cat": "Symbols", "snip": "\\pip", "syntax": "Π(expr, var, start, end)", "desc": "Product notation"},
    {"id": "sym_sqrt", "name": "√(", "insert": "√(", "cat": "Symbols", "snip": "\\sqr", "syntax": "√(expr)", "desc": "Square root"},
    {"id": "sym_mul", "name": "×", "insert": "×", "cat": "Symbols", "snip": "\\mul", "syntax": "a × b", "desc": "Multiplication"},
    {"id": "sym_div", "name": "÷", "insert": "÷", "cat": "Symbols", "snip": "\\div", "syntax": "a ÷ b", "desc": "Division"},
    {"id": "sym_neq", "name": "≠", "insert": "≠", "cat": "Symbols", "snip": "\\neq", "syntax": "a ≠ b", "desc": "Not equal"},
    {"id": "sym_leq", "name": "≤", "insert": "≤", "cat": "Symbols", "snip": "\\leq", "syntax": "a ≤ b", "desc": "Less than or equal"},
    {"id": "sym_geq", "name": "≥", "insert": "≥", "cat": "Symbols", "snip": "\\geq", "syntax": "a ≥ b", "desc": "Greater than or equal"},
    {"id": "sym_pi", "name": "𝜋", "insert": "𝜋", "cat": "Symbols", "snip": "\\pie", "syntax": "𝜋", "desc": "Pi constant"},
    {"id": "sym_e", "name": "ℯ", "insert": "ℯ", "cat": "Symbols", "snip": "\\eul", "syntax": "ℯ", "desc": "Euler's number"},
    {"id": "sym_inf", "name": "∞", "insert": "∞", "cat": "Symbols", "snip": "\\inf", "syntax": "∞", "desc": "Infinity"},
    {"id": "sym_deg", "name": "°", "insert": "°", "cat": "Symbols", "snip": "\\deg", "syntax": "x°", "desc": "Degree symbol"},
    {"id": "sym_bold_a", "name": "𝒂", "insert": "𝒂", "cat": "Symbols", "snip": "\\bba", "syntax": "𝒂", "desc": "Bold-italic variable a"},
    {"id": "sym_bold_x", "name": "𝒙", "insert": "𝒙", "cat": "Symbols", "snip": "\\bbx", "syntax": "𝒙", "desc": "Bold-italic variable x"},
    {"id": "ide_mprint", "name": "mprint(", "insert": "mprint(", "cat": "IDE Helper", "snip": "\\mpr", "syntax": "mprint(col1, col2, ...)", "desc": "IDE helper: adds a matrix row; compiles to trn(augment(listToMat(...)))"},
    {"id": "ide_vswap", "name": "var-swap", "insert": "fx|lim(y,y,var)=x⇒fx\n", "cat": "IDE Helper", "snip": "\\vsw", "syntax": "fx|lim(y,y,var)=x⇒fx", "desc": "Casio trick: swap variable held in `var` to dummy `x`"},

    {"id": "fn_piecewise", "name": "piecewise", "insert": "piecewise(", "cat": "CAS/Algebra", "snip": "\\pcw", "syntax": "piecewise(c1, v1 [, c2, v2, ...], def)", "desc": "Piecewise / hybrid conditional expression"},
    {"id": "fn_judge", "name": "judge", "insert": "judge(", "cat": "CAS/Algebra", "snip": "\\jdg", "syntax": "judge(expr)", "desc": "Returns TRUE or FALSE for condition"},
    {"id": "fn_isPrime", "name": "isPrime", "insert": "isPrime(", "cat": "CAS/Algebra", "snip": "\\isp", "syntax": "isPrime(n)", "desc": "Checks if integer is prime"},
    {"id": "fn_solve", "name": "solve", "insert": "solve(", "cat": "CAS/Algebra", "snip": "\\sol", "syntax": "solve(eq, var)", "desc": "Solve equation symbolically"},
    {"id": "fn_cSolve", "name": "cSolve", "insert": "cSolve(", "cat": "CAS/Algebra", "snip": "\\cso", "syntax": "cSolve(eq, var)", "desc": "Solve equation over complex numbers"},
    {"id": "fn_dSolve", "name": "dSolve", "insert": "dSolve(", "cat": "CAS/Algebra", "snip": "\\dso", "syntax": "dSolve(ode, x, y)", "desc": "Solve differential equation"},
    {"id": "fn_diff", "name": "diff", "insert": "diff(", "cat": "CAS/Calculus", "snip": "\\dif", "syntax": "diff(expr, var [, order])", "desc": "Derivative of expression"},
    {"id": "fn_impDiff", "name": "impDiff", "insert": "impDiff(", "cat": "CAS/Calculus", "snip": "\\imp", "syntax": "impDiff(eq, x, y)", "desc": "Implicit differentiation"},
    {"id": "fn_lim", "name": "lim", "insert": "lim(", "cat": "CAS/Calculus", "snip": "\\lim", "syntax": "lim(expr, var, point [, dir])", "desc": "Limit of expression"},
    {"id": "fn_simplify", "name": "simplify", "insert": "simplify(", "cat": "CAS/Algebra", "snip": "\\sim", "syntax": "simplify(expr)", "desc": "Simplify algebraic expression"},
    {"id": "fn_expand", "name": "expand", "insert": "expand(", "cat": "CAS/Algebra", "snip": "\\exp", "syntax": "expand(expr)", "desc": "Expand polynomial/expression"},
    {"id": "fn_factor", "name": "factor", "insert": "factor(", "cat": "CAS/Algebra", "snip": "\\fac", "syntax": "factor(expr)", "desc": "Factorize expression"},
    {"id": "fn_propFrac", "name": "propFrac", "insert": "propFrac(", "cat": "CAS/Algebra", "snip": "\\prp", "syntax": "propFrac(expr [, var])", "desc": "Proper fraction / partial fraction"},
    {"id": "fn_approx", "name": "approx", "insert": "approx(", "cat": "CAS/Algebra", "snip": "\\app", "syntax": "approx(expr)", "desc": "Decimal approximation"},
    {"id": "fn_combine", "name": "combine", "insert": "combine(", "cat": "CAS/Algebra", "snip": "\\cmb", "syntax": "combine(expr)", "desc": "Combine fractions/logs"},
    {"id": "fn_tCollect", "name": "tCollect", "insert": "tCollect(", "cat": "CAS/Algebra", "snip": "\\tcl", "syntax": "tCollect(expr)", "desc": "Collect trig terms"},
    {"id": "fn_tExpand", "name": "tExpand", "insert": "tExpand(", "cat": "CAS/Algebra", "snip": "\\tex", "syntax": "tExpand(expr)", "desc": "Expand trig terms"},
    {"id": "fn_fMin", "name": "fMin", "insert": "fMin(", "cat": "CAS/Calculus", "snip": "\\fmn", "syntax": "fMin(expr, var [, low, high])", "desc": "Find minimum value"},
    {"id": "fn_fMax", "name": "fMax", "insert": "fMax(", "cat": "CAS/Calculus", "snip": "\\fmx", "syntax": "fMax(expr, var [, low, high])", "desc": "Find maximum value"},
    {"id": "fn_tanLine", "name": "tanLine", "insert": "tanLine(", "cat": "CAS/Calculus", "snip": "\\tan", "syntax": "tanLine(expr, var, x0)", "desc": "Tangent line equation"},
    {"id": "fn_normal", "name": "normal", "insert": "normal(", "cat": "CAS/Calculus", "snip": "\\nrm", "syntax": "normal(expr, var, x0)", "desc": "Normal line equation"},
    {"id": "fn_arcLen", "name": "arcLen", "insert": "arcLen(", "cat": "CAS/Calculus", "snip": "\\arc", "syntax": "arcLen(expr, var, a, b)", "desc": "Arc length"},
    {"id": "fn_taylor", "name": "taylor", "insert": "taylor(", "cat": "CAS/Calculus", "snip": "\\tay", "syntax": "taylor(expr, var, order, pt)", "desc": "Taylor polynomial"},
    {"id": "fn_exchange", "name": "exchange", "insert": "exchange(", "cat": "CAS/Algebra", "snip": "\\xch", "syntax": "exchange(expr, old, new)", "desc": "Substitute sub-expression"},

    {"id": "fn_listToMat", "name": "listToMat", "insert": "listToMat(", "cat": "Matrix/List", "snip": "\\ltm", "syntax": "listToMat(L1 [, L2, ...])", "desc": "Convert lists into matrix columns"},
    {"id": "fn_matToList", "name": "matToList", "insert": "matToList(", "cat": "Matrix/List", "snip": "\\mtl", "syntax": "matToList(Mat, col)", "desc": "Extract column from matrix as list"},
    {"id": "fn_augment", "name": "augment", "insert": "augment(", "cat": "Matrix/List", "snip": "\\aug", "syntax": "augment(Mat1, Mat2)", "desc": "Join two matrices/lists horizontally"},
    {"id": "fn_trn", "name": "trn", "insert": "trn(", "cat": "Matrix/List", "snip": "\\trn", "syntax": "trn(Mat)", "desc": "Transpose matrix"},
    {"id": "fn_det", "name": "det", "insert": "det(", "cat": "Matrix/List", "snip": "\\det", "syntax": "det(Mat)", "desc": "Determinant of square matrix"},
    {"id": "fn_rref", "name": "rref", "insert": "rref(", "cat": "Matrix/List", "snip": "\\rre", "syntax": "rref(Mat)", "desc": "Reduced row echelon form"},
    {"id": "fn_ref", "name": "ref", "insert": "ref(", "cat": "Matrix/List", "snip": "\\ref", "syntax": "ref(Mat)", "desc": "Row echelon form"},
    {"id": "fn_ident", "name": "ident", "insert": "ident(", "cat": "Matrix/List", "snip": "\\ide", "syntax": "ident(n)", "desc": "n x n identity matrix"},
    {"id": "fn_fill", "name": "fill", "insert": "fill(", "cat": "Matrix/List", "snip": "\\fil", "syntax": "fill(val, rows [, cols])", "desc": "Create filled list or matrix"},
    {"id": "fn_subMat", "name": "subMat", "insert": "subMat(", "cat": "Matrix/List", "snip": "\\sub", "syntax": "subMat(Mat, r1, c1, r2, c2)", "desc": "Extract submatrix"},
    {"id": "fn_rowDim", "name": "rowDim", "insert": "rowDim(", "cat": "Matrix/List", "snip": "\\rdm", "syntax": "rowDim(Mat)", "desc": "Number of rows"},
    {"id": "fn_colDim", "name": "colDim", "insert": "colDim(", "cat": "Matrix/List", "snip": "\\cdm", "syntax": "colDim(Mat)", "desc": "Number of columns"},
    {"id": "fn_dim", "name": "dim", "insert": "dim(", "cat": "Matrix/List", "snip": "\\dim", "syntax": "dim(listOrMat)", "desc": "Dimension / length"},
    {"id": "fn_seq", "name": "seq", "insert": "seq(", "cat": "Matrix/List", "snip": "\\seq", "syntax": "seq(expr, var, start, end [, step])", "desc": "Generate sequence list"},
    {"id": "fn_sum", "name": "sum", "insert": "sum(", "cat": "Matrix/List", "snip": "\\sum", "syntax": "sum(list)", "desc": "Sum elements of list"},
    {"id": "fn_prod", "name": "prod", "insert": "prod(", "cat": "Matrix/List", "snip": "\\prd", "syntax": "prod(list)", "desc": "Product of list elements"},
    {"id": "fn_sortA", "name": "sortA", "insert": "sortA(", "cat": "Matrix/List", "snip": "\\sra", "syntax": "sortA(list)", "desc": "Sort ascending"},
    {"id": "fn_sortD", "name": "sortD", "insert": "sortD(", "cat": "Matrix/List", "snip": "\\srd", "syntax": "sortD(list)", "desc": "Sort descending"},
    {"id": "fn_dotP", "name": "dotP", "insert": "dotP(", "cat": "Matrix/List", "snip": "\\dot", "syntax": "dotP(v1, v2)", "desc": "Vector dot product"},
    {"id": "fn_crossP", "name": "crossP", "insert": "crossP(", "cat": "Matrix/List", "snip": "\\crs", "syntax": "crossP(v1, v2)", "desc": "Vector cross product"},
    {"id": "fn_unitV", "name": "unitV", "insert": "unitV(", "cat": "Matrix/List", "snip": "\\uni", "syntax": "unitV(v)", "desc": "Unit vector"},
    {"id": "fn_norm", "name": "norm", "insert": "norm(", "cat": "Matrix/List", "snip": "\\nrmv", "syntax": "norm(v)", "desc": "Vector magnitude / norm"},
    {"id": "fn_angle", "name": "angle", "insert": "angle(", "cat": "Matrix/List", "snip": "\\ang", "syntax": "angle(v1, v2)", "desc": "Angle between vectors"},

    {"id": "fn_sin", "name": "sin", "insert": "sin(", "cat": "Math/Trig", "snip": "\\sin", "syntax": "sin(x)", "desc": "Sine"},
    {"id": "fn_cos", "name": "cos", "insert": "cos(", "cat": "Math/Trig", "snip": "\\cos", "syntax": "cos(x)", "desc": "Cosine"},
    {"id": "fn_tan", "name": "tan", "insert": "tan(", "cat": "Math/Trig", "snip": "\\tns", "syntax": "tan(x)", "desc": "Tangent"},
    {"id": "fn_ln", "name": "ln", "insert": "ln(", "cat": "Math/Trig", "snip": "\\lnx", "syntax": "ln(x)", "desc": "Natural logarithm"},
    {"id": "fn_log", "name": "log", "insert": "log(", "cat": "Math/Trig", "snip": "\\log", "syntax": "log(base, x) or log(x)", "desc": "Logarithm"},
    {"id": "fn_abs", "name": "abs", "insert": "abs(", "cat": "Math/Trig", "snip": "\\abs", "syntax": "abs(x)", "desc": "Absolute value"},
    {"id": "fn_int", "name": "int", "insert": "int(", "cat": "Math/Trig", "snip": "\\itg", "syntax": "int(x)", "desc": "Integer part (toward 0)"},
    {"id": "fn_intg", "name": "intg", "insert": "intg(", "cat": "Math/Trig", "snip": "\\ing", "syntax": "intg(x)", "desc": "Greatest integer <= x (floor)"},
    {"id": "fn_frac", "name": "frac", "insert": "frac(", "cat": "Math/Trig", "snip": "\\frc", "syntax": "frac(x)", "desc": "Fractional part"},
    {"id": "fn_round", "name": "round", "insert": "round(", "cat": "Math/Trig", "snip": "\\rnd", "syntax": "round(x [, digits])", "desc": "Round number"},
    {"id": "fn_mod", "name": "mod", "insert": "mod(", "cat": "Math/Trig", "snip": "\\mod", "syntax": "mod(a, b)", "desc": "Modulo remainder"},
    {"id": "fn_gcd", "name": "gcd", "insert": "gcd(", "cat": "Math/Trig", "snip": "\\gcd", "syntax": "gcd(a, b)", "desc": "Greatest common divisor"},
    {"id": "fn_lcm", "name": "lcm", "insert": "lcm(", "cat": "Math/Trig", "snip": "\\lcm", "syntax": "lcm(a, b)", "desc": "Least common multiple"},
    {"id": "fn_nCr", "name": "nCr", "insert": "nCr(", "cat": "Math/Trig", "snip": "\\ncr", "syntax": "nCr(n, r)", "desc": "Combinations"},
    {"id": "fn_nPr", "name": "nPr", "insert": "nPr(", "cat": "Math/Trig", "snip": "\\npr", "syntax": "nPr(n, r)", "desc": "Permutations"},
    {"id": "fn_re", "name": "re", "insert": "re(", "cat": "Complex", "snip": "\\rex", "syntax": "re(z)", "desc": "Real part of complex number"},
    {"id": "fn_im", "name": "im", "insert": "im(", "cat": "Complex", "snip": "\\imx", "syntax": "im(z)", "desc": "Imaginary part of complex number"},
    {"id": "fn_arg", "name": "arg", "insert": "arg(", "cat": "Complex", "snip": "\\arg", "syntax": "arg(z)", "desc": "Argument angle"},
    {"id": "fn_conjg", "name": "conjg", "insert": "conjg(", "cat": "Complex", "snip": "\\cnj", "syntax": "conjg(z)", "desc": "Complex conjugate"},
    {"id": "fn_compToPol", "name": "compToPol", "insert": "compToPol(", "cat": "Complex", "snip": "\\ctp", "syntax": "compToPol(z)", "desc": "Convert to polar form"},
    {"id": "fn_compToRect", "name": "compToRect", "insert": "compToRect(", "cat": "Complex", "snip": "\\ctr", "syntax": "compToRect(z)", "desc": "Convert to rectangular form"},

    {"id": "fn_mean", "name": "mean", "insert": "mean(", "cat": "Stats/Prob", "snip": "\\mea", "syntax": "mean(list [, freq])", "desc": "Arithmetic mean"},
    {"id": "fn_median", "name": "median", "insert": "median(", "cat": "Stats/Prob", "snip": "\\med", "syntax": "median(list)", "desc": "Median"},
    {"id": "fn_stdDev", "name": "stdDev", "insert": "stdDev(", "cat": "Stats/Prob", "snip": "\\std", "syntax": "stdDev(list)", "desc": "Sample standard deviation"},
    {"id": "fn_variance", "name": "variance", "insert": "variance(", "cat": "Stats/Prob", "snip": "\\var", "syntax": "variance(list)", "desc": "Sample variance"},
    {"id": "fn_normPDf", "name": "normPDf", "insert": "normPDf(", "cat": "Stats/Prob", "snip": "\\npd", "syntax": "normPDf(x [, sigma, mu])", "desc": "Normal PDF"},
    {"id": "fn_normCDf", "name": "normCDf", "insert": "normCDf(", "cat": "Stats/Prob", "snip": "\\ncd", "syntax": "normCDf(low, up [, sigma, mu])", "desc": "Normal CDF"},
    {"id": "fn_invNormCDf", "name": "invNormCDf", "insert": "invNormCDf(", "cat": "Stats/Prob", "snip": "\\inc", "syntax": "invNormCDf([tail,] area [, sigma, mu])", "desc": "Inverse Normal CDF"},
    {"id": "fn_binomPDf", "name": "binomPDf", "insert": "binomPDf(", "cat": "Stats/Prob", "snip": "\\bpd", "syntax": "binomPDf(x, n, p)", "desc": "Binomial PDF"},
    {"id": "fn_binomCDf", "name": "binomCDf", "insert": "binomCDf(", "cat": "Stats/Prob", "snip": "\\bcd", "syntax": "binomCDf(low, up, n, p)", "desc": "Binomial CDF"},
    {"id": "fn_poissonPDf", "name": "poissonPDf", "insert": "poissonPDf(", "cat": "Stats/Prob", "snip": "\\ppd", "syntax": "poissonPDf(x, lambda)", "desc": "Poisson PDF"},
    {"id": "fn_poissonCDf", "name": "poissonCDf", "insert": "poissonCDf(", "cat": "Stats/Prob", "snip": "\\pcd", "syntax": "poissonCDf(low, up, lambda)", "desc": "Poisson CDF"},
    {"id": "fn_geoPDf", "name": "geoPDf", "insert": "geoPDf(", "cat": "Stats/Prob", "snip": "\\gpd", "syntax": "geoPDf(x, p)", "desc": "Geometric PDF"},
    {"id": "fn_geoCDf", "name": "geoCDf", "insert": "geoCDf(", "cat": "Stats/Prob", "snip": "\\gcd", "syntax": "geoCDf(low, up, p)", "desc": "Geometric CDF"},

    {"id": "cmd_GetType", "name": "GetType", "insert": "GetType ", "cat": "Strings/Types", "snip": "\\gty", "syntax": "GetType expr, var", "desc": "Stores type string (NUM, STR, EXPR, LIST, MAT)"},
    {"id": "cmd_StrSrc", "name": "StrSrc", "insert": "StrSrc ", "cat": "Strings/Types", "snip": "\\srs", "syntax": "StrSrc s1, s2, out [, start]", "desc": "1-indexed substring search into out"},
    {"id": "cmd_StrLen", "name": "StrLen", "insert": "StrLen ", "cat": "Strings/Types", "snip": "\\sln", "syntax": "StrLen s, out", "desc": "Stores length of string s into out"},
    {"id": "cmd_StrLeft", "name": "StrLeft", "insert": "StrLeft ", "cat": "Strings/Types", "snip": "\\slf", "syntax": "StrLeft s, n, out", "desc": "First n chars of s into out"},
    {"id": "cmd_StrRight", "name": "StrRight", "insert": "StrRight ", "cat": "Strings/Types", "snip": "\\srt", "syntax": "StrRight s, n, out", "desc": "Last n chars of s into out"},
    {"id": "cmd_StrMid", "name": "StrMid", "insert": "StrMid ", "cat": "Strings/Types", "snip": "\\smd", "syntax": "StrMid s, start, out [, n]", "desc": "Substring from 1-indexed start"},
    {"id": "cmd_StrJoin", "name": "StrJoin", "insert": "StrJoin ", "cat": "Strings/Types", "snip": "\\sjn", "syntax": "StrJoin s1, s2, out", "desc": "Concatenates s1 + s2 into out"},
    {"id": "cmd_StrLwr", "name": "StrLwr", "insert": "StrLwr ", "cat": "Strings/Types", "snip": "\\slw", "syntax": "StrLwr s, out", "desc": "Lowercase s into out"},
    {"id": "cmd_StrUpr", "name": "StrUpr", "insert": "StrUpr ", "cat": "Strings/Types", "snip": "\\sup", "syntax": "StrUpr s, out", "desc": "Uppercase s into out"},
    {"id": "cmd_StrCmp", "name": "StrCmp", "insert": "StrCmp ", "cat": "Strings/Types", "snip": "\\scm", "syntax": "StrCmp s1, s2, out", "desc": "Compare strings (-1, 0, 1)"},
    {"id": "cmd_ExpToStr", "name": "ExpToStr", "insert": "ExpToStr ", "cat": "Strings/Types", "snip": "\\ets", "syntax": "ExpToStr expr, out", "desc": "Convert expression to string"},
    {"id": "fn_strToExp", "name": "strToExp", "insert": "strToExp(", "cat": "Strings/Types", "snip": "\\ste", "syntax": "strToExp(str)", "desc": "Parse string into expression"},
    {"id": "cmd_NumToStr", "name": "NumToStr", "insert": "NumToStr ", "cat": "Strings/Types", "snip": "\\nts", "syntax": "NumToStr num, out", "desc": "Convert number to string"},
    {"id": "cmd_StrToNum", "name": "StrToNum", "insert": "StrToNum ", "cat": "Strings/Types", "snip": "\\stn", "syntax": "StrToNum str, out", "desc": "Convert string to number"},

    {"id": "cmd_Local", "name": "Local", "insert": "Local ", "cat": "Control/I/O", "snip": "\\loc", "syntax": "Local v1, v2, ...", "desc": "Declare local variables"},
    {"id": "cmd_DelVar", "name": "DelVar", "insert": "DelVar ", "cat": "Control/I/O", "snip": "\\dvr", "syntax": "DelVar v1, v2, ...", "desc": "Delete global variables"},
    {"id": "cmd_Return", "name": "Return", "insert": "Return ", "cat": "Control/I/O", "snip": "\\ret", "syntax": "Return [expr]", "desc": "Return result to Main / caller"},
    {"id": "cmd_Print", "name": "Print", "insert": "Print ", "cat": "Control/I/O", "snip": "\\prt", "syntax": "Print expr", "desc": "Print to top output screen"},
    {"id": "cmd_PrintNatural", "name": "PrintNatural", "insert": "PrintNatural ", "cat": "Control/I/O", "snip": "\\prn", "syntax": "PrintNatural expr", "desc": "Print formatted math to top screen"},
    {"id": "cmd_Locate", "name": "Locate", "insert": "Locate ", "cat": "Control/I/O", "snip": "\\lct", "syntax": "Locate x, y, expr", "desc": "Display text at pixel (x, y)"},
    {"id": "cmd_Message", "name": "Message", "insert": "Message ", "cat": "Control/I/O", "snip": "\\msg", "syntax": "Message body [, title]", "desc": "Show OK/Cancel popup dialog"},
    {"id": "cmd_Input", "name": "Input", "insert": "Input ", "cat": "Control/I/O", "snip": "\\inp", "syntax": "Input var [, prompt]", "desc": "Prompt user for number/expr"},
    {"id": "cmd_InputStr", "name": "InputStr", "insert": "InputStr ", "cat": "Control/I/O", "snip": "\\ins", "syntax": "InputStr var [, prompt]", "desc": "Prompt user for string"},
    {"id": "cmd_ClrText", "name": "ClrText", "insert": "ClrText", "cat": "Control/I/O", "snip": "\\clr", "syntax": "ClrText", "desc": "Clear output screen"},
]

HANDBOOK_COMMANDS = {
    "GetType": (2, 2, 2), "StrSrc": (3, 4, 3), "StrLen": (2, 2, 2),
    "StrLeft": (3, 3, 3), "StrRight": (3, 3, 3), "StrMid": (3, 4, 3),
    "StrJoin": (3, 3, 3), "StrLwr": (2, 2, 2), "StrUpr": (2, 2, 2),
    "StrCmp": (3, 3, 3), "ExpToStr": (2, 2, 2), "NumToStr": (2, 2, 2),
    "StrToNum": (2, 2, 2), "Input": (1, 2, 1), "InputStr": (1, 2, 1),
    "Print": (1, 1, None), "PrintNatural": (1, 1, None),
    "Locate": (3, 3, None), "Disp": (1, 20, None), "Message": (1, 2, None),
    "Local": (1, 99, None), "DelVar": (1, 99, None), "Return": (0, 1, None),
    "ClrText": (0, 0, None), "Pause": (0, 0, None), "Stop": (0, 0, None), "Break": (0, 0, None),
}

BUILTIN_FUNCS = {
    item["name"] for item in CASIO_CATALOG
    if item["insert"].endswith("(") and item["name"] not in ("∫(", "√(", "Σ(", "Π(", "mprint(")
} | {
    "sqrt", "mprint", "asin", "acos", "atan", "sinh", "cosh", "tanh",
    "asinh", "acosh", "atanh", "cot", "sec", "csc", "floor", "ceil",
    "min", "max", "exp", "signum", "binomialPDf", "binomialCDf",
    "tPDf", "tCDf", "rand", "randList", "inv", "eigVl"
}

KEYWORDS = {
    "If", "Then", "ElseIf", "Else", "IfEnd", "For", "To", "Step", "Next",
    "While", "WhileEnd", "Do", "LpWhile", "Switch", "Case", "Default",
    "SwitchEnd", "And", "Or", "Not", "Xor", "Try", "Except", "TryEnd",
    "TRUE", "FALSE"
} | set(HANDBOOK_COMMANDS.keys())

ALL_KNOWN_NAMES = KEYWORDS | BUILTIN_FUNCS
LOWER_CANONICAL_MAP = {n.lower(): n for n in ALL_KNOWN_NAMES}

IDENT_CHAR_RE = r"[A-Za-z0-9_\U0001D468-\U0001D49B]"
IDENT_START_RE = r"[A-Za-z_\U0001D468-\U0001D49B]"


# ==============================================================================
# XCP PACKING / UNPACKING
# ==============================================================================

def find_unmapped_chars(text: str):
    raw = text.replace("\r\n", "\n").replace("\r", "\n").encode("utf-8")
    for hex_in, hex_out in FROM_UTF8_STEPS:
        raw = raw.replace(bytes.fromhex(hex_in), bytes.fromhex(hex_out))
    issues, i, line_no = [], 0, 1
    while i < len(raw):
        b = raw[i]
        if b == ord("\n"):
            line_no += 1
            i += 1
        elif 0x20 <= b <= 0x7E or b == ord("\t"):
            i += 1
        elif b in (0xEC, 0xED, 0xEE) and i + 1 < len(raw):
            i += 2
        else:
            issues.append(f"Line {line_no}: unsupported byte 0x{b:02x} (not in ClassPad encoding table)")
            i += 1
    return issues


def encode_to_cp400(text: str) -> bytes:
    raw = text.replace("\r\n", "\n").replace("\r", "\n").encode("utf-8")
    for hex_in, hex_out in FROM_UTF8_STEPS:
        raw = raw.replace(bytes.fromhex(hex_in), bytes.fromhex(hex_out))
    return raw


def decode_from_cp400(raw: bytes) -> str:
    out = raw
    for hex_in, hex_out in TO_UTF8_STEPS:
        out = out.replace(bytes.fromhex(hex_in), bytes.fromhex(hex_out))
    return out.replace(b"\r", b"\n").decode("utf-8", errors="replace")


def pack_xcp_bytes(text: str, varname: str = "file", folname: str = "main", convert_newlines: bool = True) -> bytes:
    varname = re.sub(r"[^A-Za-z0-9_]", "", varname)[:8] or "file"
    folname = re.sub(r"[^A-Za-z0-9_]", "", folname)[:8] or "main"
    encoded = encode_to_cp400(text)
    checksum = 0x00
    out = io.BytesIO()

    def upd(v):
        nonlocal checksum
        checksum = (checksum - v) & 0xFF

    def wb(b: bytes):
        out.write(b)
        for x in b:
            upd(x)

    def whb(n: int):
        out.write(f"{(n & 0xFF):02x}".encode("ascii"))
        upd(n & 0xFF)

    def whl(n: int):
        for s in (24, 16, 8, 0):
            whb((n >> s) & 0xFF)

    def putc(c: int):
        out.write(bytes([c & 0xFF]))
        upd(c & 0xFF)

    def wbl(n: int, big: bool):
        for s in ((24, 16, 8, 0) if big else (0, 8, 16, 24)):
            putc((n >> s) & 0xFF)

    wb(b"VCP.XDATA\x00")
    whl(0x5F4D4353)
    whb(len(folname) + 1)
    wb(folname.encode("ascii") + b"\x00")
    whb(len(varname) + 1)
    wb(varname.encode("ascii") + b"\x00")
    whl(0x00000031)
    wb(bytes([ord(folname[i]) if i < len(folname) else 0xFF for i in range(16)]))
    wb(bytes([ord(varname[i]) if i < len(varname) else 0xFF for i in range(16)]))

    addr_len1 = out.tell()
    out.write(b"\x00\x00\x00\x00")
    wb(b"GUQ" + b"\xff" * 10)
    addr_len1asc = out.tell()
    out.write(b"\x00" * 8)
    addr_len2 = out.tell()
    out.write(b"\x00" * 4)
    wb(b"\x00" * 9)

    data_len, i, n = 0, 0, len(encoded)
    while i < n:
        ch = encoded[i]
        if convert_newlines:
            if ch in (0xEC, 0xED, 0xEE) and i + 1 < n:
                putc(ch)
                putc(encoded[i + 1])
                data_len += 2
                i += 2
                continue
            if ch == ord("\r"):
                putc(ord("\r"))
                data_len += 1
                i += 2 if (i + 1 < n and encoded[i + 1] == ord("\n")) else 1
                continue
            if ch == ord("\n"):
                ch = ord("\r")
        putc(ch)
        data_len += 1
        i += 1

    wb(b"\x00\xff")
    pad = (0 - (4 + 9 + data_len + 2)) & 0x03
    wb(b"\x00" * pad)

    len1 = 4 + 9 + data_len + 2 + pad
    out.seek(addr_len1)
    wbl(len1, True)
    out.seek(addr_len1asc)
    whl(len1)
    out.seek(addr_len2)
    wbl(data_len + 3, False)
    out.seek(0, os.SEEK_END)
    whb(checksum)
    return out.getvalue()


def unpack_xcp_bytes(data: bytes) -> dict:
    s = io.BytesIO(data)
    if s.read(10) != b"VCP.XDATA\x00":
        raise ValueError("Invalid XCP header.")
    s.seek(8, os.SEEK_CUR)
    f_len = int(s.read(2).decode("ascii"), 16)
    fol = s.read(f_len).rstrip(b"\x00").decode("ascii", errors="replace")
    v_len = int(s.read(2).decode("ascii"), 16)
    var = s.read(v_len).rstrip(b"\x00").decode("ascii", errors="replace")
    s.seek(65, os.SEEK_CUR)
    len2_val = int.from_bytes(s.read(4), "little")
    if len2_val < 3:
        raise ValueError("Structural data format integrity error (likely tokenized Program, not Program(Text)).")
    s.seek(9, os.SEEK_CUR)
    return {"folder": fol, "name": var, "text": decode_from_cp400(s.read(len2_val - 3))}


# ==============================================================================
# WORKSPACE (udfs/ + tools/library/) & META.JSON MANAGEMENT
# ==============================================================================

def ensure_udfs_dir():
    os.makedirs(os.path.join(UDFS_DIR, "main"), exist_ok=True)
    os.makedirs(os.path.join(UDFS_DIR, "library"), exist_ok=True)


def safe_file_path(rel_path: str) -> str:
    rel_path = rel_path.replace("\\", "/").lstrip("/")
    if rel_path.startswith(TOOLS_LIB_PREFIX):
        sub = rel_path[len(TOOLS_LIB_PREFIX):]
        full = os.path.abspath(os.path.join(TOOLS_LIBRARY_DIR, sub))
        if not full.startswith(os.path.abspath(TOOLS_LIBRARY_DIR)):
            raise ValueError("Invalid path outside tools/library.")
        return full
    full = os.path.abspath(os.path.join(UDFS_DIR, rel_path))
    if not full.startswith(os.path.abspath(UDFS_DIR)):
        raise ValueError("Invalid path outside udfs folder.")
    return full


def _derive_category_and_topic(rel_txt_path: str):
    if rel_txt_path.startswith(TOOLS_LIB_PREFIX):
        sub = rel_txt_path[len(TOOLS_LIB_PREFIX):]
        name = os.path.splitext(os.path.basename(sub))[0]
        return "library", "tools/library", name

    parts = rel_txt_path.replace("\\", "/").split("/")
    category = parts[0] if len(parts) > 1 else "main"
    name = os.path.splitext(parts[-1])[0]
    middle = parts[1:-1]
    if middle and middle[-1].lower().startswith(name.lower()):
        topic_parts = middle[:-1]
    else:
        topic_parts = middle
    return category, "/".join(topic_parts), name


def list_udf_files():
    ensure_udfs_dir()
    files = []
    for root, _, filenames in os.walk(UDFS_DIR):
        for fn in sorted(filenames):
            if fn.endswith(".txt"):
                full = os.path.join(root, fn)
                rel = os.path.relpath(full, UDFS_DIR).replace("\\", "/")
                cat, topic, name = _derive_category_and_topic(rel)
                files.append({"path": rel, "folder": cat, "wace_topic": topic, "name": name, "in_tools_lib": False})

    if os.path.isdir(TOOLS_LIBRARY_DIR):
        for root, _, filenames in os.walk(TOOLS_LIBRARY_DIR):
            for fn in sorted(filenames):
                if fn.endswith(".txt"):
                    full = os.path.join(root, fn)
                    rel = TOOLS_LIB_PREFIX + os.path.relpath(full, TOOLS_LIBRARY_DIR).replace("\\", "/")
                    name = os.path.splitext(fn)[0]
                    files.append({"path": rel, "folder": "library", "wace_topic": "tools/library", "name": name, "in_tools_lib": True})
    return files


def read_meta_for_txt(txt_full_path: str, rel_txt_path: str) -> dict:
    udf_dir = os.path.dirname(txt_full_path)
    meta_path = os.path.join(udf_dir, "meta.json")
    cat, topic, name = _derive_category_and_topic(rel_txt_path)
    mtime_str = datetime.fromtimestamp(os.path.getmtime(txt_full_path)).strftime("%Y-%m-%d")

    defaults = {
        "name": name, "category": cat, "wace_topic": topic,
        "owner": git_user_name() or "", "dependencies": [],
        "input_types": {},
        "status": "in-progress", "qa_verified": False, "approved": False,
        "lifecycle": "active", "activity": "working", "notes": "",
        "last_updated": mtime_str,
    }
    if os.path.isfile(meta_path):
        try:
            with open(meta_path, "r", encoding="utf-8") as f:
                loaded = json.load(f)
            if isinstance(loaded, dict):
                defaults.update(loaded)
        except Exception:
            pass
    return defaults


def write_meta_for_txt(txt_full_path: str, rel_txt_path: str, updates: dict = None):
    if rel_txt_path.startswith(TOOLS_LIB_PREFIX):
        meta_path = os.path.join(os.path.dirname(txt_full_path), "meta.json")
        if not os.path.isfile(meta_path):
            return read_meta_for_txt(txt_full_path, rel_txt_path)
    else:
        meta_path = os.path.join(os.path.dirname(txt_full_path), "meta.json")

    meta = read_meta_for_txt(txt_full_path, rel_txt_path)
    if updates:
        meta.update(updates)
    meta["last_updated"] = datetime.now().strftime("%Y-%m-%d")
    with open(meta_path, "w", encoding="utf-8") as f:
        json.dump(meta, f, indent=2)
    return meta


def _find_xcp_artifacts(txt_full_path: str, name: str):
    d = os.path.dirname(txt_full_path)
    entries = os.listdir(d) if os.path.isdir(d) else []
    prog_p = next((os.path.join(d, e) for e in entries if e.lower().endswith(("-(program).xcp", "-(function).xcp"))), None)
    text_p = next((os.path.join(d, e) for e in entries if e.lower().endswith("-(text).xcp") or e.lower() == f"{name.lower()}.xcp"), None)
    return prog_p, text_p


def get_full_inventory() -> dict:
    items = []
    for f in list_udf_files():
        if f["in_tools_lib"]:
            continue
        rel = f["path"]
        full = safe_file_path(rel)
        meta = read_meta_for_txt(full, rel)
        prog_p, text_p = _find_xcp_artifacts(full, f["name"])
        ready = (
            meta.get("status") == "finished"
            and bool(meta.get("approved")) is True
            and meta.get("lifecycle") == "active"
            and bool(meta.get("qa_verified")) is True
        )
        items.append({
            "path": rel,
            "folder": meta.get("category", f["folder"]),
            "wace_topic": meta.get("wace_topic", f["wace_topic"]),
            "name": meta.get("name", f["name"]),
            "owner": meta.get("owner", ""),
            "dependencies": meta.get("dependencies", []),
            "input_types": meta.get("input_types", {}),
            "status": meta.get("status", "in-progress"),
            "qa_verified": bool(meta.get("qa_verified", False)),
            "approved": bool(meta.get("approved", False)),
            "lifecycle": meta.get("lifecycle", "active"),
            "activity": meta.get("activity", "working"),
            "notes": meta.get("notes", ""),
            "last_updated": meta.get("last_updated", ""),
            "has_txt": True,
            "has_text_xcp": bool(text_p),
            "has_program_xcp": bool(prog_p),
            "ready_to_sell": ready,
        })

    summary = {
        "total": len(items),
        "ready_to_sell": sum(1 for x in items if x["ready_to_sell"]),
        "finished": sum(1 for x in items if x["status"] == "finished"),
        "approved": sum(1 for x in items if x["approved"]),
        "verified": sum(1 for x in items if x["qa_verified"]),
        "working": sum(1 for x in items if x["activity"] == "working"),
        "idle": sum(1 for x in items if x["activity"] == "idle"),
        "retired": sum(1 for x in items if x["lifecycle"] == "retired"),
    }
    return {"items": items, "summary": summary, "udfs_dir": UDFS_DIR, "tools_library_dir": TOOLS_LIBRARY_DIR, "repo_root": REPO_ROOT}


def resolve_subprogram(call_name: str, current_folder: str):
    if "\\" in call_name:
        fol, name = call_name.split("\\", 1)
        search_roots = [(TOOLS_LIBRARY_DIR, TOOLS_LIB_PREFIX)] if fol.lower() == "library" else []
        search_roots.append((os.path.join(UDFS_DIR, fol), ""))
    else:
        name = call_name
        search_roots = [
            (TOOLS_LIBRARY_DIR, TOOLS_LIB_PREFIX),
            (os.path.join(UDFS_DIR, current_folder), ""),
            (os.path.join(UDFS_DIR, "library"), ""),
            (os.path.join(UDFS_DIR, "main"), ""),
        ]

    target_lower = f"{name.lower()}.txt"
    for sdir, prefix in search_roots:
        if not os.path.isdir(sdir):
            continue
        for root, _, fns in os.walk(sdir):
            for fn in fns:
                if fn.lower() == target_lower:
                    full = os.path.join(root, fn)
                    rel = (prefix + os.path.relpath(full, sdir).replace("\\", "/")) if prefix else os.path.relpath(full, UDFS_DIR).replace("\\", "/")
                    cat, _, _ = _derive_category_and_topic(rel)
                    with open(full, "r", encoding="utf-8") as f:
                        return {"path": rel, "folder": cat, "name": call_name, "code": f.read()}
    return None


# ==============================================================================
# PARSING, MPRINT + VAR-SWAP COMPILER, LINTER
# ==============================================================================

def split_top_level(s: str, sep: str = ",") -> list:
    parts, buf, depth, in_str, i = [], [], 0, False, 0
    while i < len(s):
        ch = s[i]
        if ch == '"':
            in_str = not in_str
            buf.append(ch)
        elif not in_str:
            if ch in "([{":
                depth += 1
                buf.append(ch)
            elif ch in ")]}":
                depth = max(0, depth - 1)
                buf.append(ch)
            elif depth == 0 and s[i:i + len(sep)] == sep:
                parts.append("".join(buf).strip())
                buf = []
                i += len(sep)
                continue
            else:
                buf.append(ch)
        else:
            buf.append(ch)
        i += 1
    tail = "".join(buf).strip()
    if tail or parts:
        parts.append(tail)
    return parts


def strip_comments(line: str) -> str:
    in_str = False
    for i, ch in enumerate(line):
        if ch == '"':
            in_str = not in_str
        elif not in_str:
            if ch == "'" or line[i:i + 2] == "//":
                return line[:i].strip()
    return line.strip()


def extract_calls_and_idents(expr: str):
    calls, idents = [], []
    cleaned = re.sub(r'"[^"]*"', '""', expr)
    for m in re.finditer(rf"({IDENT_START_RE}{IDENT_CHAR_RE}*(?:\\{IDENT_START_RE}{IDENT_CHAR_RE}*)?)\s*(\()?", cleaned):
        name, is_call = m.group(1), (m.group(2) == "(")
        if name in KEYWORDS:
            continue
        if is_call:
            calls.append(name)
        else:
            idents.append(name)
    return calls, idents


def compile_mprint_to_casio(code: str):
    lines = code.replace("\r\n", "\n").replace("\r", "\n").split("\n")
    mprints, depth = [], 0
    has_manual_return, has_conditional_mprint = False, False

    for idx, raw in enumerate(lines):
        s = strip_comments(raw)
        if not s:
            continue
        if re.match(r"^(If|For|While|Do)\b", s):
            depth += 1
        elif s in ("IfEnd", "Next", "WhileEnd") or re.match(r"^LpWhile\b", s):
            depth = max(0, depth - 1)
        if re.match(r"^Return\b", s):
            has_manual_return = True

        m_mp = re.match(r"^mprint\s*\((.*)\)$", s)
        if m_mp:
            cols = split_top_level(m_mp.group(1), ",")
            mprints.append((idx, len(cols), cols, depth > 0))
            if depth > 0:
                has_conditional_mprint = True

    if not mprints:
        return code, []

    errors = []
    expected_cols = mprints[0][1]
    if expected_cols == 0:
        errors.append(f"Line {mprints[0][0] + 1}: mprint() requires at least 1 column.")
    for idx, col_count, _, _ in mprints[1:]:
        if col_count != expected_cols:
            errors.append(f"Line {idx + 1}: mprint has {col_count} column(s), expected {expected_cols} to match Line {mprints[0][0] + 1}.")

    if not has_conditional_mprint:
        m_indices = {m[0] for m in mprints}
        out_lines = [raw for idx, raw in enumerate(lines) if idx not in m_indices]
        mat_exprs = ["listToMat({" + ",".join(cols) + "})" for _, _, cols, _ in mprints]
        acc = mat_exprs[0]
        for me in mat_exprs[1:]:
            acc = f"augment({acc},{me})"
        trn_expr = f"trn({acc})"
        out_lines.append(f"{trn_expr}⇒_mp" if has_manual_return else f"Return {trn_expr}")
        return "\n".join(out_lines), errors

    out_lines = ["Local _mp,_mt", "0⇒_mp"]
    mp_map = {m[0]: m[2] for m in mprints}
    for idx, raw in enumerate(lines):
        if idx in mp_map:
            row_list = "{" + ",".join(mp_map[idx]) + "}"
            out_lines.extend([
                "GetType _mp,_mt", 'If _mt="NUM"',
                f"Then listToMat({row_list})⇒_mp",
                f"Else augment(_mp,listToMat({row_list}))⇒_mp",
                "IfEnd",
            ])
        else:
            out_lines.append(raw)
    if not has_manual_return:
        out_lines.append("Return trn(_mp)")
    return "\n".join(out_lines), errors


def compile_var_swap(code: str, input_types: dict = None, dummy_var: str = "x") -> str:
    if not input_types:
        return code
    var_names = [k for k, t in input_types.items() if t == "VAR"]
    if not var_names or "lim(y,y," in code:
        return code

    target_var = var_names[0]
    expr_names = [k for k, t in input_types.items() if t == "EXPR"]

    setup_lines = ["Local _vt,_vr"]
    for ex in expr_names:
        setup_lines.extend([
            f"GetType {ex},_vt",
            'If _vt="EXPR"',
            f"Then {ex}|lim(y,y,{target_var})={dummy_var}⇒{ex}",
            "IfEnd",
        ])

    lines = code.replace("\r\n", "\n").replace("\r", "\n").split("\n")
    insert_at = 0
    for idx, raw in enumerate(lines):
        s = strip_comments(raw)
        if not s or re.match(r"^Local\b", s):
            insert_at = idx + 1
        else:
            break

    merged = lines[:insert_at] + setup_lines + lines[insert_at:]
    final_lines = []
    for raw in merged:
        s = strip_comments(raw)
        m_ret = re.match(r"^Return\s+(.+)$", s)
        if m_ret:
            ret_expr = m_ret.group(1).strip()
            final_lines.extend([
                f"({ret_expr})⇒_vr",
                "GetType _vr,_vt",
                'If _vt="EXPR" Or _vt="MAT" Or _vt="LIST"',
                f"Then _vr|{dummy_var}=lim(y,y,{target_var})⇒_vr",
                "IfEnd",
                "Return _vr",
            ])
        else:
            final_lines.append(raw)
    return "\n".join(final_lines)


def compile_full_casio(code: str, input_types: dict = None):
    comp, errs = compile_mprint_to_casio(code)
    comp = compile_var_swap(comp, input_types=input_types)
    return comp, errs


def lint_code(code: str, varname: str = "file", folname: str = "main", current_folder: str = "main", dismissed_inputs=None, input_types=None) -> dict:
    dismissed_set = set(dismissed_inputs or [])
    errors, warnings, info = [], [], []

    if len(varname) > 8 or not re.match(r"^[A-Za-z][A-Za-z0-9_]*$", varname):
        warnings.append(f"Program name '{varname}' should be <= 8 ASCII alphanumeric chars and not start with a digit.")
    if len(folname) > 8 or not re.match(r"^[A-Za-z][A-Za-z0-9_]*$", folname):
        warnings.append(f"Folder name '{folname}' should be <= 8 ASCII alphanumeric chars and not start with a digit.")

    compiled_preview, mp_errors = compile_full_casio(code, input_types=input_types)
    errors.extend(mp_errors)
    errors.extend(find_unmapped_chars(compiled_preview))

    lines = code.replace("\r\n", "\n").replace("\r", "\n").split("\n")
    block_stack, local_vars, deleted_vars, assigned_vars, read_vars, called_subprograms = [], set(), set(), set(), set(), set()
    expect_then, has_mprint, has_return = False, False, False

    def check_casing(tok_list, lineno):
        for t in tok_list:
            if t not in ALL_KNOWN_NAMES and t.lower() in LOWER_CANONICAL_MAP:
                errors.append(f"Line {lineno}: Wrong casing '{t}' — Casio ClassPad requires '{LOWER_CANONICAL_MAP[t.lower()]}'.")

    for lineno, raw_line in enumerate(lines, start=1):
        line = strip_comments(raw_line)
        if not line:
            continue

        in_str, bstack = False, []
        pairs = {")": "(", "]": "[", "}": "{"}
        for ch in line:
            if ch == '"':
                in_str = not in_str
            elif not in_str:
                if ch in "([{":
                    bstack.append(ch)
                elif ch in ")]}":
                    if not bstack or bstack[-1] != pairs[ch]:
                        errors.append(f"Line {lineno}: Mismatched '{ch}'.")
                        break
                    bstack.pop()
        if in_str:
            errors.append(f"Line {lineno}: Unclosed string quote \".")
        elif bstack:
            errors.append(f"Line {lineno}: Unclosed '{bstack[-1]}'.")

        if re.match(r"^If\b", line):
            has_then = bool(re.search(r"\bThen\b\s*$", line))
            block_stack.append(("If", lineno))
            expect_then = not has_then
            cond = re.sub(r"\bThen\b\s*$", "", re.sub(r"^If\b", "", line)).strip()
            calls, idents = extract_calls_and_idents(cond)
            check_casing(calls + idents, lineno)
            called_subprograms.update(calls)
            read_vars.update(v for v in idents if v not in assigned_vars and v not in local_vars)
            continue

        if expect_then:
            if line != "Then":
                warnings.append(f"Line {lineno}: Expected 'Then' after 'If'.")
            expect_then = False
            if line == "Then":
                continue

        if line == "Then":
            if not block_stack or block_stack[-1][0] not in ("If", "ElseIf"):
                errors.append(f"Line {lineno}: Unexpected 'Then'.")
            continue

        if re.match(r"^ElseIf\b", line):
            if not block_stack or block_stack[-1][0] not in ("If", "ElseIf"):
                errors.append(f"Line {lineno}: 'ElseIf' without matching 'If'.")
            else:
                block_stack[-1] = ("ElseIf", block_stack[-1][1])
                expect_then = not bool(re.search(r"\bThen\b\s*$", line))
            cond = re.sub(r"\bThen\b\s*$", "", re.sub(r"^ElseIf\b", "", line)).strip()
            calls, idents = extract_calls_and_idents(cond)
            check_casing(calls + idents, lineno)
            called_subprograms.update(calls)
            read_vars.update(v for v in idents if v not in assigned_vars and v not in local_vars)
            continue

        if line == "Else":
            if not block_stack or block_stack[-1][0] not in ("If", "ElseIf"):
                errors.append(f"Line {lineno}: 'Else' without matching 'If'.")
            else:
                block_stack[-1] = ("Else", block_stack[-1][1])
            continue

        if line == "IfEnd":
            if not block_stack or block_stack[-1][0] not in ("If", "ElseIf", "Else"):
                errors.append(f"Line {lineno}: 'IfEnd' without matching 'If'.")
            else:
                block_stack.pop()
            continue

        if re.match(r"^For\b", line):
            block_stack.append(("For", lineno))
            if "⇒" in line:
                parts = split_top_level(line[3:].strip(), "⇒")
                if len(parts) >= 2:
                    calls, idents = extract_calls_and_idents(parts[0])
                    called_subprograms.update(calls)
                    read_vars.update(v for v in idents if v not in assigned_vars and v not in local_vars)
                    mv = re.match(rf"^({IDENT_START_RE}{IDENT_CHAR_RE}*)", parts[1])
                    if mv:
                        assigned_vars.add(mv.group(1))
            continue

        if line == "Next":
            if not block_stack or block_stack[-1][0] != "For":
                errors.append(f"Line {lineno}: 'Next' without matching 'For'.")
            else:
                block_stack.pop()
            continue

        if re.match(r"^While\b", line):
            block_stack.append(("While", lineno))
            calls, idents = extract_calls_and_idents(line[5:])
            called_subprograms.update(calls)
            read_vars.update(v for v in idents if v not in assigned_vars and v not in local_vars)
            continue

        if line == "WhileEnd":
            if not block_stack or block_stack[-1][0] != "While":
                errors.append(f"Line {lineno}: 'WhileEnd' without matching 'While'.")
            else:
                block_stack.pop()
            continue

        if line == "Do":
            block_stack.append(("Do", lineno))
            continue

        if re.match(r"^LpWhile\b", line):
            if not block_stack or block_stack[-1][0] != "Do":
                errors.append(f"Line {lineno}: 'LpWhile' without matching 'Do'.")
            else:
                block_stack.pop()
            continue

        ap = split_top_level(line, "⇒")
        if len(ap) == 2:
            lhs, rhs = ap
            lhs_base = split_top_level(lhs, "|")[0]
            calls, idents = extract_calls_and_idents(lhs_base)
            check_casing(calls + idents, lineno)
            called_subprograms.update(calls)
            for ident in idents:
                if ident not in assigned_vars and ident not in local_vars:
                    read_vars.add(ident)
            if "|" in lhs:
                for g_part in split_top_level(split_top_level(lhs, "|")[1], "=")[1:]:
                    gc, gi = extract_calls_and_idents(g_part)
                    called_subprograms.update(gc)
                    for ident in gi:
                        if ident not in assigned_vars and ident not in local_vars:
                            read_vars.add(ident)
            rhs_clean = rhs.strip()
            if not re.match(rf"^{IDENT_START_RE}{IDENT_CHAR_RE}*$", rhs_clean):
                warnings.append(f"Line {lineno}: Right side of '⇒' ('{rhs_clean}') is not a simple variable name.")
            else:
                assigned_vars.add(rhs_clean)
            continue

        m_cmd = re.match(r"^([A-Za-z][A-Za-z0-9]*)\b(.*)$", line)
        if m_cmd:
            raw_cmd = m_cmd.group(1)
            if raw_cmd not in ALL_KNOWN_NAMES and raw_cmd.lower() in LOWER_CANONICAL_MAP:
                errors.append(f"Line {lineno}: Wrong casing '{raw_cmd}' — Casio ClassPad requires '{LOWER_CANONICAL_MAP[raw_cmd.lower()]}'.")
            if raw_cmd in HANDBOOK_COMMANDS:
                if raw_cmd == "Return":
                    has_return = True
                rest = m_cmd.group(2).strip()
                args = split_top_level(rest, ",") if rest else []
                min_a, max_a, out_idx = HANDBOOK_COMMANDS[raw_cmd]
                if len(args) < min_a or len(args) > max_a:
                    errors.append(f"Line {lineno}: '{raw_cmd}' expects {min_a}..{max_a} arguments, got {len(args)}.")
                if raw_cmd == "Local":
                    for a_item in args:
                        local_vars.add(a_item.strip())
                elif raw_cmd == "DelVar":
                    for a_item in args:
                        deleted_vars.add(a_item.strip())
                else:
                    for idx_a, a_item in enumerate(args, start=1):
                        if out_idx == idx_a:
                            vname = a_item.strip()
                            if not re.match(rf"^{IDENT_START_RE}{IDENT_CHAR_RE}*$", vname):
                                errors.append(f"Line {lineno}: Argument {idx_a} of '{raw_cmd}' must be a storage variable.")
                            else:
                                assigned_vars.add(vname)
                        else:
                            calls, idents = extract_calls_and_idents(a_item)
                            check_casing(calls + idents, lineno)
                            called_subprograms.update(calls)
                            for ident in idents:
                                if ident not in assigned_vars and ident not in local_vars:
                                    read_vars.add(ident)
                continue

        if re.match(r"^mprint\s*\(", line):
            has_mprint = True
        calls, idents = extract_calls_and_idents(line)
        check_casing(calls + idents, lineno)
        called_subprograms.update(calls)
        for ident in idents:
            if ident not in assigned_vars and ident not in local_vars:
                read_vars.add(ident)

    for bname, bline in block_stack:
        errors.append(f"Line {bline}: Unclosed '{bname}' block.")

    if has_mprint and has_return:
        info.append("Both mprint() and manual Return detected — manual Return will take precedence.")
    elif has_mprint:
        info.append("mprint() will auto-Return compiled matrix (no Return needed).")

    if input_types and any(t == "VAR" for t in input_types.values()):
        v_list = [k for k, t in input_types.items() if t == "VAR"]
        e_list = [k for k, t in input_types.items() if t == "EXPR"]
        if "lim(y,y," not in code:
            info.append(f"VAR swap active ({', '.join(v_list)}): converts EXPR ({', '.join(e_list) or 'none'}) to dummy 'x' and restores on Return.")

    subprograms = []
    for sp_name in sorted(called_subprograms):
        if sp_name in BUILTIN_FUNCS or sp_name.lower() in LOWER_CANONICAL_MAP:
            continue
        found = resolve_subprogram(sp_name, current_folder)
        subprograms.append({"name": sp_name, "found": bool(found), "path": found["path"] if found else None})

    leaked = sorted(v for v in assigned_vars if v not in local_vars and v not in deleted_vars)
    if leaked:
        warnings.append(f"Global variable leak risk (not in Local/DelVar): {', '.join(leaked)}")

    ignore_built_in = {"pi", "e", "π", "𝜋", "ℯ", "i", "𝒊", "x", "y", "z"}
    external_inputs = sorted(v for v in read_vars if v not in local_vars and v not in ignore_built_in)

    active_dismissed = [v for v in external_inputs if v in dismissed_set]
    if active_dismissed:
        warnings.append(
            f"Dismissed as symbolic labels: {', '.join(active_dismissed)} "
            f"(on a real ClassPad, if a global variable with that name exists in Main, it will substitute its value unless quoted)."
        )

    return {
        "errors": errors, "warnings": warnings, "info": info,
        "external_inputs": external_inputs, "local_vars": sorted(local_vars),
        "subprograms": subprograms, "compiled_preview": compiled_preview,
    }


# ==============================================================================
# PURE-PYTHON MATH & STATS HELPERS (Casio fx-CP400 Accurate Argument Orders)
# ==============================================================================

def _norm_cdf_std(z: float) -> float:
    if z == float("inf"):
        return 1.0
    if z == float("-inf"):
        return 0.0
    return 0.5 * (1.0 + math.erf(z / math.sqrt(2.0)))


def _inv_norm_std(p: float) -> float:
    """Acklam's inverse normal CDF approximation (error < 1.15e-9)."""
    if p <= 0.0:
        return float("-inf")
    if p >= 1.0:
        return float("inf")
    a = [-3.969683028665376e+01, 2.209460984245205e+02, -2.759285104469687e+02,
         1.383577518672690e+02, -3.066479806614716e+01, 2.506628277459239e+00]
    b = [-5.447609879822406e+01, 1.615858368580409e+02, -1.556989798598866e+02,
         6.680131188771972e+01, -1.328068155288572e+01]
    c = [-7.784894002430293e-03, -3.223964580411365e-01, -2.400758277161838e+00,
         -2.549732539343734e+00, 4.374664141464968e+00, 2.938163982698783e+00]
    d = [7.784695709041462e-03, 3.224671290700398e-01, 2.445134137142996e+00,
         3.754408661907416e+00]
    plow, phigh = 0.02425, 1.0 - 0.02425
    if p < plow:
        q = math.sqrt(-2.0 * math.log(p))
        return (((((c[0]*q+c[1])*q+c[2])*q+c[3])*q+c[4])*q+c[5]) / ((((d[0]*q+d[1])*q+d[2])*q+d[3])*q+1.0)
    if p <= phigh:
        q = p - 0.5
        r = q * q
        return (((((a[0]*r+a[1])*r+a[2])*r+a[3])*r+a[4])*r+a[5])*q / (((((b[0]*r+b[1])*r+b[2])*r+b[3])*r+b[4])*r+1.0)
    q = math.sqrt(-2.0 * math.log(1.0 - p))
    return -(((((c[0]*q+c[1])*q+c[2])*q+c[3])*q+c[4])*q+c[5]) / ((((d[0]*q+d[1])*q+d[2])*q+d[3])*q+1.0)


def _binom_pmf(k: int, n: int, p: float) -> float:
    if k < 0 or k > n:
        return 0.0
    return math.comb(n, k) * (p ** k) * ((1.0 - p) ** (n - k))


def _poisson_pmf(k: int, lam: float) -> float:
    if k < 0:
        return 0.0
    return math.exp(-lam) * (lam ** k) / math.factorial(k)


def _is_prime(n: int) -> bool:
    if n < 2:
        return False
    if n in (2, 3):
        return True
    if n % 2 == 0 or n % 3 == 0:
        return False
    i = 5
    while i * i <= n:
        if n % i == 0 or n % (i + 2) == 0:
            return False
        i += 6
    return True


def _mat_inv(m):
    if HAS_SYMPY:
        return sp.Matrix(m).inv().tolist()
    n = len(m)
    aug = [list(map(float, m[i])) + [1.0 if i == j else 0.0 for j in range(n)] for i in range(n)]
    for col in range(n):
        piv = max(range(col, n), key=lambda r: abs(aug[r][col]))
        if abs(aug[piv][col]) < 1e-12:
            raise ValueError("Matrix is singular.")
        aug[col], aug[piv] = aug[piv], aug[col]
        div = aug[col][col]
        aug[col] = [v / div for v in aug[col]]
        for r in range(n):
            if r != col:
                factor = aug[r][col]
                aug[r] = [aug[r][c] - factor * aug[col][c] for c in range(2 * n)]
    return [row[n:] for row in aug]


# ==============================================================================
# CASIO EXECUTION ENGINE
# ==============================================================================

class ReturnSignal(Exception):
    def __init__(self, value=None):
        self.value = value


class BreakSignal(Exception):
    pass


class StopSignal(Exception):
    pass


def format_casio_val(val) -> str:
    if isinstance(val, bool):
        return "TRUE" if val else "FALSE"
    if HAS_SYMPY and isinstance(val, sp.Basic):
        return str(val).replace("**", "^")
    if isinstance(val, complex):
        r = int(round(val.real)) if abs(val.real - round(val.real)) < 1e-9 else round(val.real, 8)
        im = int(round(val.imag)) if abs(val.imag - round(val.imag)) < 1e-9 else round(val.imag, 8)
        if im == 0:
            return str(r)
        sign = "+" if im >= 0 else "-"
        return f"{r}{sign}{abs(im)}i"
    if isinstance(val, list):
        if val and isinstance(val[0], list):
            return "[" + " ".join("[" + ", ".join(format_casio_val(c) for c in row) + "]" for row in val) + "]"
        return "{" + ", ".join(format_casio_val(x) for x in val) + "}"
    if isinstance(val, float):
        if math.isinf(val):
            return "∞" if val > 0 else "-∞"
        if abs(val - round(val)) < 1e-9:
            return str(int(round(val)))
        return f"{val:.10g}"
    return str(val)


def _subs_recursive(val, old_sym, new_val):
    if isinstance(val, list):
        return [_subs_recursive(item, old_sym, new_val) for item in val]
    if HAS_SYMPY and isinstance(val, sp.Basic):
        res = val.subs(old_sym, new_val)
        if isinstance(res, sp.Integer):
            return int(res)
        if isinstance(res, sp.Float):
            return float(res)
        return res
    return val


class CasioRunner:
    def __init__(self, current_folder="main", mocks=None, symbolic_labels=None, input_types=None, max_steps=5000):
        self.current_folder = current_folder
        self.mocks = mocks or {}
        self.symbolic_labels = set(symbolic_labels or [])
        self.input_types = input_types or {}
        self.max_steps = max_steps
        self.steps = 0
        self.screen_lines = []
        self.dialogs = []
        self.mprint_rows = []
        self.globals = {}
        self.call_depth = 0
        self._tmp_idx = 0

    def get_type(self, val) -> str:
        if HAS_SYMPY and isinstance(val, sp.Basic) and not isinstance(val, (sp.Integer, sp.Float, sp.Rational)):
            return "EXPR"
        if isinstance(val, str):
            return "STR"
        if isinstance(val, (int, float, bool, complex)):
            return "NUM"
        if isinstance(val, list):
            return "MAT" if (val and isinstance(val[0], list)) else "LIST"
        return "EXPR"

    def parse_user_input(self, raw_val: str, mode: str = "auto"):
        raw = str(raw_val).strip()
        if mode == "STR":
            return raw[1:-1] if (len(raw) >= 2 and raw[0] == '"' and raw[-1] == '"') else raw
        if mode == "NUM":
            return float(raw) if "." in raw else int(raw)
        if mode == "VAR":
            clean = re.sub(r"\s+", "", raw)
            return (sp.Symbol(clean or "x") if HAS_SYMPY else (clean or "x"))
        if mode == "EXPR":
            return self._to_sympy_expr(raw) if HAS_SYMPY else raw
        if len(raw) >= 2 and raw[0] == '"' and raw[-1] == '"':
            return raw[1:-1]
        try:
            return int(raw)
        except ValueError:
            pass
        try:
            return float(raw)
        except ValueError:
            pass
        if raw.startswith("{") and raw.endswith("}"):
            inner = raw[1:-1].strip()
            return [self.parse_user_input(x, "auto") for x in split_top_level(inner)] if inner else []
        if HAS_SYMPY and any(op in raw for op in "+-*/^()"):
            try:
                return self._to_sympy_expr(raw)
            except Exception:
                pass
        return raw

    def _to_sympy_expr(self, s: str):
        s_clean = s.replace("×", "*").replace("÷", "/").replace("−", "-").replace("√(", "sqrt(").replace("𝜋", "pi").replace("ℯ", "E").replace("∞", "oo")
        return parse_expr(s_clean, transformations=SYMPY_TRANSFORMS)

    def _preprocess_expr(self, expr: str, is_condition: bool = False) -> str:
        out, i, n, in_str = [], 0, len(expr), False
        while i < n:
            ch = expr[i]
            if ch == '"':
                in_str = not in_str
                out.append(ch)
            elif in_str:
                out.append(ch)
            elif ch == "×":
                out.append("*")
            elif ch == "÷":
                out.append("/")
            elif ch in ("−", "﹣"):
                out.append("-")
            elif ch == "^":
                out.append("**")
            elif ch == "≠":
                out.append("!=")
            elif ch == "≤":
                out.append("<=")
            elif ch == "≥":
                out.append(">=")
            elif ch == "√":
                out.append("sqrt")
            elif ch in ("π", "𝜋"):
                out.append("pi")
            elif ch == "ℯ":
                out.append("E")
            elif ch == "∞":
                out.append("oo" if HAS_SYMPY else "inf")
            elif ch == "𝒊":
                out.append("I" if HAS_SYMPY else "1j")
            elif ch == "=" and is_condition:
                prev = expr[i - 1] if i > 0 else ""
                nxt = expr[i + 1] if i + 1 < n else ""
                out.append("=" if (prev in "<>!==" or nxt == "=") else "==")
            elif ch == "{":
                out.append("[")
            elif ch == "}":
                out.append("]")
            else:
                out.append(ch)
            i += 1
        res = "".join(out)
        if is_condition:
            parts = re.split(r'("[^"]*")', res)
            for idx in range(0, len(parts), 2):
                parts[idx] = re.sub(r"\bAnd\b", " and ", parts[idx])
                parts[idx] = re.sub(r"\bOr\b", " or ", parts[idx])
                parts[idx] = re.sub(r"\bNot\b", " not ", parts[idx])
            res = "".join(parts)
        return res

    def _find_call_span(self, expr: str, fn_prefix: str):
        """Find first occurrence of fn_prefix(...) outside quotes and return (start, open_paren, end_paren)."""
        in_str = False
        i = 0
        plen = len(fn_prefix)
        while i <= len(expr) - plen:
            if expr[i] == '"':
                in_str = not in_str
                i += 1
                continue
            if not in_str and expr[i:i + plen] == fn_prefix:
                # Ensure word boundary before alphanumeric function names
                if fn_prefix[0].isalpha() and i > 0 and (expr[i - 1].isalnum() or expr[i - 1] == "_"):
                    i += 1
                    continue
                depth = 0
                j = i + plen - 1
                s2 = False
                while j < len(expr):
                    c = expr[j]
                    if c == '"':
                        s2 = not s2
                    elif not s2:
                        if c == "(":
                            depth += 1
                        elif c == ")":
                            depth -= 1
                            if depth == 0:
                                return i, i + plen - 1, j
                    j += 1
                raise ValueError(f"Unclosed '{fn_prefix})' expression.")
            i += 1
        return None

    def _store_tmp(self, env: dict, val) -> str:
        name = f"__casio_tmp_{self._tmp_idx}"
        self._tmp_idx += 1
        env[name] = val
        return name

    def _rewrite_special_calls(self, expr: str, env: dict) -> str:
        """Handle Casio lazy/equation/dummy-variable syntax: ∫, piecewise, seq, Σ, Π, solve, cSolve, judge, impDiff."""
        specials = ["∫(", "piecewise(", "seq(", "Σ(", "Π(", "solve(", "cSolve(", "judge(", "impDiff("]
        changed = True
        while changed:
            changed = False
            for sp_fn in specials:
                span = self._find_call_span(expr, sp_fn)
                if not span:
                    continue
                changed = True
                start, op_idx, end_idx = span
                args = split_top_level(expr[op_idx + 1:end_idx], ",")

                if sp_fn == "∫(":
                    if len(args) not in (2, 4):
                        raise ValueError(f"∫(...) requires 2 or 4 arguments, got {len(args)}.")
                    body_s, var_s = args[0].strip(), args[1].strip()
                    body_val = env.get(body_s, self.globals.get(body_s))
                    if len(args) == 2:
                        if not HAS_SYMPY:
                            raise RuntimeError("Indefinite integral requires SymPy (`pip install sympy`).")
                        res_val = sp.integrate(body_val if isinstance(body_val, sp.Basic) else self._to_sympy_expr(body_s), sp.Symbol(var_s))
                    else:
                        low_v, high_v = self.eval_expr(args[2], env), self.eval_expr(args[3], env)
                        if HAS_SYMPY and (isinstance(body_val, sp.Basic) or isinstance(low_v, sp.Basic) or isinstance(high_v, sp.Basic)):
                            res_val = sp.integrate(body_val if isinstance(body_val, sp.Basic) else self._to_sympy_expr(body_s), (sp.Symbol(var_s), low_v, high_v))
                        else:
                            lv, hv = float(low_v), float(high_v)
                            N = 200
                            h = (hv - lv) / N
                            if h == 0:
                                res_val = 0
                            else:
                                def f_eval(xv):
                                    le = dict(env)
                                    le[var_s] = xv
                                    return float(self.eval_expr(body_s, le))
                                tot = f_eval(lv) + f_eval(hv) + sum((4.0 if k % 2 else 2.0) * f_eval(lv + k * h) for k in range(1, N))
                                res_val = tot * h / 3.0
                                if abs(res_val - round(res_val)) < 1e-9:
                                    res_val = int(round(res_val))
                    holder = self._store_tmp(env, res_val)

                elif sp_fn == "piecewise(":
                    # piecewise(c1, v1 [, c2, v2, ...], default) OR piecewise(c1, v1, v_false)
                    if len(args) < 2:
                        raise ValueError("piecewise() requires at least 2 arguments.")
                    res_val = None
                    # Try runtime evaluation of pairs (cond, val)
                    idx_a = 0
                    matched = False
                    symbolic_pairs = []
                    use_symbolic = False
                    while idx_a + 1 < len(args):
                        cond_s, val_s = args[idx_a], args[idx_a + 1]
                        try:
                            cond_res = self.eval_expr(cond_s, env, is_condition=True)
                            if HAS_SYMPY and isinstance(cond_res, sp.Basic) and not isinstance(cond_res, (sp.logic.boolalg.BooleanTrue, sp.logic.boolalg.BooleanFalse)):
                                use_symbolic = True
                                symbolic_pairs.append((self.eval_expr(val_s, env), cond_res))
                            elif bool(cond_res):
                                res_val = self.eval_expr(val_s, env)
                                matched = True
                                break
                        except Exception:
                            if HAS_SYMPY:
                                use_symbolic = True
                                symbolic_pairs.append((self.eval_expr(val_s, env), self._to_sympy_expr(cond_s)))
                            else:
                                raise
                        idx_a += 2

                    if use_symbolic and HAS_SYMPY:
                        if idx_a < len(args):
                            symbolic_pairs.append((self.eval_expr(args[idx_a], env), True))
                        res_val = sp.Piecewise(*symbolic_pairs)
                    elif not matched:
                        res_val = self.eval_expr(args[idx_a], env) if idx_a < len(args) else 0
                    holder = self._store_tmp(env, res_val)

                elif sp_fn in ("seq(", "Σ(", "Π("):
                    if len(args) not in (4, 5):
                        raise ValueError(f"{sp_fn}) requires 4 or 5 arguments.")
                    body_s, var_s = args[0], args[1].strip()
                    st_v = self.eval_expr(args[2], env)
                    en_v = self.eval_expr(args[3], env)
                    step_v = self.eval_expr(args[4], env) if len(args) == 5 else 1
                    vals = []
                    cur = st_v
                    guard = 0
                    while (cur <= en_v) if step_v >= 0 else (cur >= en_v):
                        guard += 1
                        if guard > 5000:
                            raise RuntimeError("seq/Σ/Π exceeded 5000 iterations.")
                        le = dict(env)
                        le[var_s] = cur
                        vals.append(self.eval_expr(body_s, le))
                        cur = cur + step_v
                    if sp_fn == "seq(":
                        res_val = vals
                    elif sp_fn == "Σ(":
                        res_val = sum(vals)
                    else:
                        res_val = math.prod(vals)
                    holder = self._store_tmp(env, res_val)

                elif sp_fn in ("solve(", "cSolve(", "impDiff("):
                    if not HAS_SYMPY:
                        raise RuntimeError(f"{sp_fn}) requires SymPy (`pip install sympy`).")
                    eq_s = args[0]
                    if "=" in eq_s and "==" not in eq_s and "<=" not in eq_s and ">=" not in eq_s and "!=" not in eq_s:
                        lhs_s, rhs_s = split_top_level(eq_s, "=")[0:2]
                        eq_expr = self.eval_expr(lhs_s, env) - self.eval_expr(rhs_s, env)
                    else:
                        eq_expr = self.eval_expr(eq_s, env)

                    if sp_fn == "impDiff(":
                        vx, vy = sp.Symbol(args[1].strip()), sp.Symbol(args[2].strip())
                        res_val = sp.simplify(-sp.diff(eq_expr, vx) / sp.diff(eq_expr, vy))
                    else:
                        var_s = sp.Symbol(args[1].strip()) if len(args) >= 2 else sp.Symbol("x")
                        sols = sp.solve(eq_expr, var_s)
                        if sp_fn == "solve(":
                            sols = [s for s in sols if s.is_real is not False]
                        res_val = sols[0] if len(sols) == 1 else (sols if sols else "No Solution")
                    holder = self._store_tmp(env, res_val)

                elif sp_fn == "judge(":
                    cond_val = bool(self.eval_expr(args[0], env, is_condition=True))
                    holder = self._store_tmp(env, cond_val)

                expr = expr[:start] + holder + expr[end_idx + 1:]
                break
        return expr

    def _resolve_var_holder(self, tok: str, scope: dict):
        tok = tok.strip()
        m_lim = re.match(r"^lim\s*\(\s*([^,]+)\s*,\s*\1\s*,\s*(.+?)\s*\)$", tok)
        if m_lim:
            val = self.eval_expr(m_lim.group(2).strip(), scope)
            return val if (HAS_SYMPY and isinstance(val, sp.Symbol)) else (sp.Symbol(str(val)) if HAS_SYMPY else str(val))
        return sp.Symbol(tok) if HAS_SYMPY else tok

    def _eval_given_operator(self, expr: str, scope: dict):
        parts = split_top_level(expr, "|")
        base_val = self.eval_expr(parts[0], scope)
        subs_pairs = []
        for cond_part in parts[1:]:
            for assign in re.split(r"\bAnd\b", cond_part):
                if "=" in assign:
                    k_str, v_str = split_top_level(assign, "=")[0:2]
                    old_sym = self._resolve_var_holder(k_str, scope)
                    v_clean = v_str.strip()
                    m_lim = re.match(r"^lim\s*\(\s*([^,]+)\s*,\s*\1\s*,\s*(.+?)\s*\)$", v_clean)
                    new_val = self._resolve_var_holder(v_clean, scope) if m_lim else self.eval_expr(v_clean, scope)
                    subs_pairs.append((old_sym, new_val))

        if HAS_SYMPY and (isinstance(base_val, sp.Basic) or isinstance(base_val, list)):
            res = base_val
            for old_s, new_v in subs_pairs:
                res = _subs_recursive(res, old_s, new_v)
            return res

        new_scope = dict(scope)
        for old_s, new_v in subs_pairs:
            new_scope[str(old_s)] = new_v
        return self.eval_expr(str(base_val), new_scope)

    def _builtin_namespace(self) -> dict:
        def fn_listToMat(*lists):
            if not lists:
                return [[]]
            cols = [list(l) if isinstance(l, list) else [l] for l in lists]
            nrows = max(len(c) for c in cols)
            return [[c[r] if r < len(c) else 0 for c in cols] for r in range(nrows)]

        def fn_matToList(mat, col_idx):
            c = int(col_idx) - 1
            return [row[c] for row in mat]

        def fn_augment(m1, m2):
            if not m1:
                return m2
            if not m2:
                return m1
            if not isinstance(m1[0], list):
                return list(m1) + list(m2)
            return [list(r1) + list(r2) for r1, r2 in zip(m1, m2)]

        def fn_trn(mat):
            if not mat or not isinstance(mat[0], list):
                return [[x] for x in mat]
            return [[mat[r][c] for r in range(len(mat))] for c in range(len(mat[0]))]

        def fn_subMat(mat, r1, c1, r2=None, c2=None):
            r1i, c1i = int(r1) - 1, int(c1) - 1
            r2i = int(r2) if r2 is not None else len(mat)
            c2i = int(c2) if c2 is not None else len(mat[0])
            return [row[c1i:c2i] for row in mat[r1i:r2i]]

        def fn_mprint(*cols):
            if self.mprint_rows and len(cols) != len(self.mprint_rows[0]):
                raise RuntimeError(f"mprint() column mismatch: expected {len(self.mprint_rows[0])}, got {len(cols)}.")
            self.mprint_rows.append(list(cols))
            return list(cols)

        def fn_normPDf(x, sigma=1.0, mu=0.0):
            s, m = float(sigma), float(mu)
            return (1.0 / (s * math.sqrt(2.0 * math.pi))) * math.exp(-0.5 * ((float(x) - m) / s) ** 2)

        def fn_normCDf(low, up, sigma=1.0, mu=0.0):
            s, m = float(sigma), float(mu)
            lv = float("-inf") if str(low) in ("-oo", "-inf") else float(low)
            hv = float("inf") if str(up) in ("oo", "inf") else float(up)
            z1 = float("-inf") if math.isinf(lv) and lv < 0 else (lv - m) / s
            z2 = float("inf") if math.isinf(hv) and hv > 0 else (hv - m) / s
            return _norm_cdf_std(z2) - _norm_cdf_std(z1)

        def fn_invNormCDf(*args):
            # invNormCDf(area) | invNormCDf(area, sigma, mu) | invNormCDf(tail, area, sigma, mu)
            tail, sigma, mu = "L", 1.0, 0.0
            if len(args) == 1:
                area = float(args[0])
            elif len(args) == 2:
                if isinstance(args[0], str) or args[0] in (-1, 0, 1):
                    tail, area = str(args[0]).upper(), float(args[1])
                else:
                    area, sigma = float(args[0]), float(args[1])
            elif len(args) == 3:
                if isinstance(args[0], str):
                    tail, area, sigma = args[0].upper(), float(args[1]), float(args[2])
                else:
                    area, sigma, mu = float(args[0]), float(args[1]), float(args[2])
            else:
                tail, area, sigma, mu = str(args[0]).upper(), float(args[1]), float(args[2]), float(args[3])

            if tail in ("R", "1"):
                z = _inv_norm_std(1.0 - area)
            elif tail in ("C", "0"):
                z = _inv_norm_std(0.5 + area / 2.0)
            else:
                z = _inv_norm_std(area)
            return mu + sigma * z

        def fn_binomPDf(x, n, p):
            if isinstance(x, list):
                return [_binom_pmf(int(k), int(n), float(p)) for k in x]
            return _binom_pmf(int(x), int(n), float(p))

        def fn_binomCDf(*args):
            if len(args) == 3:
                low, up, n, p = 0, int(args[0]), int(args[1]), float(args[2])
            else:
                low, up, n, p = int(args[0]), int(args[1]), int(args[2]), float(args[3])
            return sum(_binom_pmf(k, n, p) for k in range(max(0, low), min(n, up) + 1))

        def fn_poissonPDf(x, lam):
            return _poisson_pmf(int(x), float(lam))

        def fn_poissonCDf(low, up, lam):
            return sum(_poisson_pmf(k, float(lam)) for k in range(max(0, int(low)), int(up) + 1))

        def fn_geoPDf(x, p):
            k, pr = int(x), float(p)
            return pr * ((1.0 - pr) ** (k - 1)) if k >= 1 else 0.0

        def fn_geoCDf(low, up, p):
            pr = float(p)
            return sum(pr * ((1.0 - pr) ** (k - 1)) for k in range(max(1, int(low)), int(up) + 1))

        def fn_stdDev(lst):
            n = len(lst)
            m = sum(lst) / n
            return math.sqrt(sum((x - m) ** 2 for x in lst) / (n - 1))

        def fn_variance(lst):
            n = len(lst)
            m = sum(lst) / n
            return sum((x - m) ** 2 for x in lst) / (n - 1)

        def fn_dotP(v1, v2):
            a = [c for r in v1 for c in (r if isinstance(r, list) else [r])]
            b = [c for r in v2 for c in (r if isinstance(r, list) else [r])]
            return sum(x * y for x, y in zip(a, b))

        def fn_crossP(v1, v2):
            a = [c for r in v1 for c in (r if isinstance(r, list) else [r])]
            b = [c for r in v2 for c in (r if isinstance(r, list) else [r])]
            return [a[1]*b[2] - a[2]*b[1], a[2]*b[0] - a[0]*b[2], a[0]*b[1] - a[1]*b[0]]

        def fn_norm(v):
            a = [c for r in v for c in (r if isinstance(r, list) else [r])]
            return math.sqrt(sum(x ** 2 for x in a))

        def fn_unitV(v):
            a = [c for r in v for c in (r if isinstance(r, list) else [r])]
            mag = math.sqrt(sum(x ** 2 for x in a))
            return [x / mag for x in a]

        def fn_angle(v1, v2):
            return math.acos(max(-1.0, min(1.0, fn_dotP(v1, v2) / (fn_norm(v1) * fn_norm(v2)))))

        ns = {
            "__builtins__": {},
            "TRUE": True, "FALSE": False, "inf": float("inf"),
            "pi": sp.pi if HAS_SYMPY else math.pi, "E": sp.E if HAS_SYMPY else math.e, "e": sp.E if HAS_SYMPY else math.e,
            "I": sp.I if HAS_SYMPY else 1j, "oo": sp.oo if HAS_SYMPY else float("inf"),
            "sin": sp.sin if HAS_SYMPY else math.sin, "cos": sp.cos if HAS_SYMPY else math.cos, "tan": sp.tan if HAS_SYMPY else math.tan,
            "asin": sp.asin if HAS_SYMPY else math.asin, "acos": sp.acos if HAS_SYMPY else math.acos, "atan": sp.atan if HAS_SYMPY else math.atan,
            "sinh": sp.sinh if HAS_SYMPY else math.sinh, "cosh": sp.cosh if HAS_SYMPY else math.cosh, "tanh": sp.tanh if HAS_SYMPY else math.tanh,
            "asinh": sp.asinh if HAS_SYMPY else math.asinh, "acosh": sp.acosh if HAS_SYMPY else math.acosh, "atanh": sp.atanh if HAS_SYMPY else math.atanh,
            "cot": (lambda x: 1.0 / math.tan(x)) if not HAS_SYMPY else sp.cot,
            "sec": (lambda x: 1.0 / math.cos(x)) if not HAS_SYMPY else sp.sec,
            "csc": (lambda x: 1.0 / math.sin(x)) if not HAS_SYMPY else sp.csc,
            "ln": sp.log if HAS_SYMPY else math.log,
            "log": (lambda b, x=None: sp.log(x, b) if (HAS_SYMPY and x is not None) else (math.log10(b) if x is None else math.log(x, b))),
            "exp": sp.exp if HAS_SYMPY else math.exp, "abs": abs, "int": int, "intg": math.floor,
            "frac": lambda x: x - int(x), "round": round, "floor": math.floor, "ceil": math.ceil,
            "signum": lambda x: (1 if x > 0 else (-1 if x < 0 else 0)),
            "sqrt": sp.sqrt if HAS_SYMPY else math.sqrt, "min": min, "max": max,
            "dim": lambda x: [len(x), len(x[0])] if (isinstance(x, list) and x and isinstance(x[0], list)) else len(x),
            "rowDim": len, "colDim": lambda m: len(m[0]) if m else 0,
            "sum": sum, "prod": math.prod, "mean": lambda l: sum(l) / len(l),
            "median": lambda l: sorted(l)[len(l) // 2], "stdDev": fn_stdDev, "variance": fn_variance,
            "sortA": sorted, "sortD": lambda l: sorted(l, reverse=True),
            "mod": lambda a, b: a % b, "gcd": math.gcd, "lcm": math.lcm, "nCr": math.comb, "nPr": math.perm,
            "isPrime": lambda n: _is_prime(int(n)),
            "rand": lambda a=None, b=None: random.random() if a is None else random.randint(int(a), int(b)),
            "randList": lambda n, a=1, b=10: [random.randint(int(a), int(b)) for _ in range(int(n))],
            "listToMat": fn_listToMat, "matToList": fn_matToList, "augment": fn_augment, "trn": fn_trn,
            "subMat": fn_subMat, "inv": _mat_inv,
            "fill": lambda val, r, c=None: [val] * int(r) if c is None else [[val] * int(c) for _ in range(int(r))],
            "ident": lambda n: [[1 if i == j else 0 for j in range(int(n))] for i in range(int(n))],
            "dotP": fn_dotP, "crossP": fn_crossP, "norm": fn_norm, "unitV": fn_unitV, "angle": fn_angle,
            "mprint": fn_mprint,
            "normPDf": fn_normPDf, "normCDf": fn_normCDf, "invNormCDf": fn_invNormCDf,
            "binomPDf": fn_binomPDf, "binomialPDf": fn_binomPDf,
            "binomCDf": fn_binomCDf, "binomialCDf": fn_binomCDf,
            "poissonPDf": fn_poissonPDf, "poissonCDf": fn_poissonCDf,
            "geoPDf": fn_geoPDf, "geoCDf": fn_geoCDf,
            "re": lambda z: sp.re(z) if (HAS_SYMPY and isinstance(z, sp.Basic)) else complex(z).real,
            "im": lambda z: sp.im(z) if (HAS_SYMPY and isinstance(z, sp.Basic)) else complex(z).imag,
            "arg": lambda z: sp.arg(z) if (HAS_SYMPY and isinstance(z, sp.Basic)) else cmath.phase(z),
            "conjg": lambda z: sp.conjugate(z) if (HAS_SYMPY and isinstance(z, sp.Basic)) else complex(z).conjugate(),
            "strToExp": lambda s: self._to_sympy_expr(s) if HAS_SYMPY else s,
            "approx": lambda x: float(x.evalf()) if (HAS_SYMPY and isinstance(x, sp.Basic)) else float(x),
        }
        if HAS_SYMPY:
            def fn_tanLine(ex, v, x0):
                y0 = ex.subs(v, x0)
                m = sp.diff(ex, v).subs(v, x0)
                return sp.simplify(y0 + m * (v - x0))

            def fn_normal(ex, v, x0):
                y0 = ex.subs(v, x0)
                m = sp.diff(ex, v).subs(v, x0)
                return sp.simplify(y0 - (1 / m) * (v - x0))

            def fn_fMin(ex, v, a=None, b=None):
                pts = [c for c in sp.solve(sp.diff(ex, v), v) if c.is_real is not False]
                if a is not None and b is not None:
                    pts = [p for p in pts if a <= p <= b] + [a, b]
                return min(ex.subs(v, p) for p in pts) if pts else ex

            def fn_fMax(ex, v, a=None, b=None):
                pts = [c for c in sp.solve(sp.diff(ex, v), v) if c.is_real is not False]
                if a is not None and b is not None:
                    pts = [p for p in pts if a <= p <= b] + [a, b]
                return max(ex.subs(v, p) for p in pts) if pts else ex

            ns.update({
                "diff": lambda ex, v, n=1: sp.diff(ex, v, n),
                "lim": lambda ex, v, pt, d="+": pt if ex == v else sp.limit(ex, v, pt),
                "simplify": sp.simplify, "expand": sp.expand, "factor": sp.factor,
                "propFrac": sp.apart, "combine": sp.together,
                "tExpand": sp.expand_trig, "tCollect": sp.trigsimp,
                "exchange": lambda ex, old, new: ex.subs(old, new) if isinstance(ex, sp.Basic) else ex,
                "tanLine": fn_tanLine, "normal": fn_normal,
                "arcLen": lambda ex, v, a, b: sp.integrate(sp.sqrt(1 + sp.diff(ex, v) ** 2), (v, a, b)),
                "taylor": lambda ex, v, order, pt=0: sp.series(ex, v, pt, int(order) + 1).removeO(),
                "fMin": fn_fMin, "fMax": fn_fMax,
                "det": lambda m: sp.Matrix(m).det(),
                "rref": lambda m: sp.Matrix(m).rref()[0].tolist(),
                "ref": lambda m: sp.Matrix(m).echelon_form().tolist(),
                "eigVl": lambda m: list(sp.Matrix(m).eigenvals().keys()),
                "dSolve": lambda ode, x, y: sp.dsolve(ode, y),
            })
        return ns

    def _call_subprogram(self, name: str, *args):
        if self.call_depth > 25:
            raise RuntimeError(f"Maximum recursion depth exceeded calling '{name}'.")
        sub = resolve_subprogram(name, self.current_folder)
        if sub is None:
            if name in self.mocks and self.mocks[name].strip():
                mock_env = dict(self.globals)
                for idx, val in enumerate(args):
                    mock_env[f"arg{idx}"] = val
                    if idx < 6:
                        mock_env[["x", "y", "z", "a", "b", "c"][idx]] = val
                return self.eval_expr(self.mocks[name].strip(), mock_env)
            return sp.Function(name)(*args) if HAS_SYMPY else f"{name}({', '.join(format_casio_val(a) for a in args)})"

        self.call_depth += 1
        try:
            return self.execute(sub["code"], {f"arg{idx}": val for idx, val in enumerate(args)}, folder=sub["folder"])
        finally:
            self.call_depth -= 1

    def eval_expr(self, expr: str, scope: dict, is_condition: bool = False):
        expr = expr.strip()
        if not expr:
            return None
        if "|" in expr and not is_condition and len(split_top_level(expr, "|")) >= 2:
            return self._eval_given_operator(expr, scope)

        local_eval_scope = dict(scope)
        expr = self._rewrite_special_calls(expr, local_eval_scope)

        py_expr = self._preprocess_expr(expr, is_condition=is_condition)
        eval_ns = self._builtin_namespace()

        for k, v in self.globals.items():
            if k.isidentifier():
                eval_ns[k] = v
        for k, v in local_eval_scope.items():
            if k.isidentifier():
                eval_ns[k] = v
        for sym_label in self.symbolic_labels:
            if sym_label not in eval_ns:
                eval_ns[sym_label] = sp.Symbol(sym_label) if HAS_SYMPY else sym_label

        calls, _ = extract_calls_and_idents(expr)
        for c_name in calls:
            if c_name not in eval_ns and c_name not in BUILTIN_FUNCS:
                if "\\" in c_name:
                    alias = "_cp_call_" + re.sub(r"[^A-Za-z0-9_]", "_", c_name)
                    py_expr = py_expr.replace(c_name + "(", alias + "(")
                    eval_ns[alias] = (lambda n: lambda *a: self._call_subprogram(n, *a))(c_name)
                else:
                    eval_ns[c_name] = (lambda n: lambda *a: self._call_subprogram(n, *a))(c_name)

        parts = re.split(r'("[^"]*")', py_expr)
        alias_map = {}

        def repl(m):
            tok = m.group(0)
            if tok in ("and", "or", "not", "True", "False"):
                return tok
            if any(ord(c) > 127 for c in tok):
                alias = "_cp_" + "_".join(f"{ord(c):x}" for c in tok)
                alias_map[alias] = tok
                return alias
            return tok

        for idx in range(0, len(parts), 2):
            parts[idx] = re.sub(rf"{IDENT_START_RE}{IDENT_CHAR_RE}*", repl, parts[idx])
        for alias, orig in alias_map.items():
            if orig in local_eval_scope:
                eval_ns[alias] = local_eval_scope[orig]
            elif orig in self.globals:
                eval_ns[alias] = self.globals[orig]
            elif orig in self.symbolic_labels:
                eval_ns[alias] = sp.Symbol(orig) if HAS_SYMPY else orig
        py_expr = "".join(parts)

        for mv in ("x", "y", "z"):
            if mv not in eval_ns and HAS_SYMPY:
                eval_ns[mv] = sp.Symbol(mv)

        try:
            return eval(py_expr, eval_ns, eval_ns)
        except NameError as ne:
            raise RuntimeError(f"Undefined variable/function in '{expr}': {ne} (give it a value or click × in Test Inputs if it's a label)")
        except Exception as exc:
            raise RuntimeError(f"Error evaluating '{expr}': {exc}")

    def _set_var(self, name: str, value, scope: dict, local_names: set):
        if name in local_names:
            scope[name] = value
        else:
            self.globals[name] = value
            if name in scope:
                scope[name] = value

    def _get_var(self, name: str, scope: dict):
        if name in scope:
            return scope[name]
        if name in self.globals:
            return self.globals[name]
        raise RuntimeError(f"Variable '{name}' is not initialized.")

    def execute(self, code: str, initial_vars=None, folder=None):
        prev_fol = self.current_folder
        if folder:
            self.current_folder = folder

        scope = dict(initial_vars or {})
        for k, v in scope.items():
            self.globals[k] = v

        var_names = [k for k, t in self.input_types.items() if t == "VAR"]
        active_var_sym = None
        if self.call_depth == 0 and var_names and "lim(y,y," not in code and HAS_SYMPY:
            vn = var_names[0]
            if vn in scope:
                active_var_sym = scope[vn] if isinstance(scope[vn], sp.Symbol) else sp.Symbol(str(scope[vn]))
                dummy_x = sp.Symbol("x")
                for ex_name, t in self.input_types.items():
                    if t == "EXPR" and ex_name in scope and isinstance(scope[ex_name], sp.Basic):
                        scope[ex_name] = _subs_recursive(scope[ex_name], active_var_sym, dummy_x)
                        self.globals[ex_name] = scope[ex_name]

        lines = [strip_comments(l) for l in code.replace("\r\n", "\n").replace("\r", "\n").split("\n")]
        norm_lines = []
        for idx, l in enumerate(lines, start=1):
            if not l:
                continue
            m_if = re.match(r"^(If|ElseIf)\s+(.+?)\s+Then$", l)
            if m_if:
                norm_lines.append((idx, f"{m_if.group(1)} {m_if.group(2)}"))
                norm_lines.append((idx, "Then"))
            else:
                norm_lines.append((idx, l))

        def restore_ret(val):
            if active_var_sym is not None and val is not None and HAS_SYMPY:
                return _subs_recursive(val, sp.Symbol("x"), active_var_sym)
            return val

        try:
            self._exec_block(norm_lines, 0, len(norm_lines), scope, set())
            if self.mprint_rows and self.call_depth == 0:
                return restore_ret(self.mprint_rows)
            return None
        except ReturnSignal as rs:
            return restore_ret(rs.value) if self.call_depth == 0 else rs.value
        except StopSignal:
            return None
        finally:
            self.current_folder = prev_fol

    def _find_if_branches(self, lines, start_idx):
        branches, i, depth = [], start_idx + 1, 0
        cur_cond = lines[start_idx][1][2:].strip()
        if i < len(lines) and lines[i][1] == "Then":
            i += 1
        cur_start = i
        while i < len(lines):
            txt = lines[i][1]
            if re.match(r"^If\b", txt):
                depth += 1
            elif txt == "IfEnd":
                if depth == 0:
                    branches.append((cur_cond, cur_start, i))
                    return branches, i + 1
                depth -= 1
            elif depth == 0 and re.match(r"^ElseIf\b", txt):
                branches.append((cur_cond, cur_start, i))
                cur_cond = txt[6:].strip()
                i += 1
                if i < len(lines) and lines[i][1] == "Then":
                    i += 1
                cur_start = i
                continue
            elif depth == 0 and txt == "Else":
                branches.append((cur_cond, cur_start, i))
                cur_cond = None
                cur_start = i + 1
            i += 1
        raise RuntimeError(f"Line {lines[start_idx][0]}: Unclosed 'If' block.")

    def _find_end(self, lines, start_idx, open_re, close_str):
        depth, i = 0, start_idx + 1
        while i < len(lines):
            txt = lines[i][1]
            if re.match(open_re, txt):
                depth += 1
            elif txt == close_str or (close_str == "LpWhile" and re.match(r"^LpWhile\b", txt)):
                if depth == 0:
                    return i
                depth -= 1
            i += 1
        raise RuntimeError(f"Line {lines[start_idx][0]}: Missing '{close_str}'.")

    def _exec_block(self, lines, start, end, scope, local_names):
        i = start
        while i < end:
            self.steps += 1
            if self.steps > self.max_steps:
                raise RuntimeError(f"Exceeded {self.max_steps} steps (infinite loop?).")
            lineno, line = lines[i]

            if re.match(r"^If\b", line):
                branches, next_i = self._find_if_branches(lines, i)
                for cond, bs, be in branches:
                    if cond is None or bool(self.eval_expr(cond, scope, is_condition=True)):
                        self._exec_block(lines, bs, be, scope, local_names)
                        break
                i = next_i
                continue

            if re.match(r"^For\b", line):
                end_i = self._find_end(lines, i, r"^For\b", "Next")
                mf = re.match(rf"^For\s+(.+?)\s*⇒\s*({IDENT_START_RE}{IDENT_CHAR_RE}*)\s+To\s+(.+?)(?:\s+Step\s+(.+))?$", line)
                if not mf:
                    raise RuntimeError(f"Line {lineno}: Invalid For syntax.")
                sv, vn, ev = self.eval_expr(mf.group(1), scope), mf.group(2), self.eval_expr(mf.group(3), scope)
                st = self.eval_expr(mf.group(4), scope) if mf.group(4) else 1
                self._set_var(vn, sv, scope, local_names)
                try:
                    while (self._get_var(vn, scope) <= ev) if st >= 0 else (self._get_var(vn, scope) >= ev):
                        self._exec_block(lines, i + 1, end_i, scope, local_names)
                        self._set_var(vn, self._get_var(vn, scope) + st, scope, local_names)
                except BreakSignal:
                    pass
                i = end_i + 1
                continue

            if re.match(r"^While\b", line):
                end_i = self._find_end(lines, i, r"^While\b", "WhileEnd")
                cond = line[5:].strip()
                try:
                    while bool(self.eval_expr(cond, scope, is_condition=True)):
                        self.steps += 1
                        if self.steps > self.max_steps:
                            raise RuntimeError("While loop exceeded max steps.")
                        self._exec_block(lines, i + 1, end_i, scope, local_names)
                except BreakSignal:
                    pass
                i = end_i + 1
                continue

            if line == "Do":
                end_i = self._find_end(lines, i, r"^Do$", "LpWhile")
                cond = lines[end_i][1][7:].strip()
                try:
                    while True:
                        self._exec_block(lines, i + 1, end_i, scope, local_names)
                        if not bool(self.eval_expr(cond, scope, is_condition=True)):
                            break
                except BreakSignal:
                    pass
                i = end_i + 1
                continue

            self._exec_line(lineno, line, scope, local_names)
            i += 1

    def _exec_line(self, lineno: int, line: str, scope: dict, local_names: set):
        ap = split_top_level(line, "⇒")
        if len(ap) == 2:
            self._set_var(ap[1].strip(), self.eval_expr(ap[0], scope), scope, local_names)
            return

        mc = re.match(r"^([A-Za-z][A-Za-z0-9]*)\b(.*)$", line)
        if mc and mc.group(1) in HANDBOOK_COMMANDS:
            cmd, rest = mc.group(1), mc.group(2).strip()
            args = split_top_level(rest, ",") if rest else []

            if cmd == "Local":
                for v in args:
                    local_names.add(v.strip())
                    scope.setdefault(v.strip(), 0)
            elif cmd == "DelVar":
                for v in args:
                    scope.pop(v.strip(), None)
                    self.globals.pop(v.strip(), None)
            elif cmd == "Return":
                raise ReturnSignal(self.eval_expr(args[0], scope) if args else None)
            elif cmd == "Break":
                raise BreakSignal()
            elif cmd == "Stop":
                raise StopSignal()
            elif cmd in ("Print", "PrintNatural", "Disp"):
                self.screen_lines.append({"kind": "print", "text": "  ".join(format_casio_val(self.eval_expr(a, scope)) for a in args)})
            elif cmd == "Locate":
                self.screen_lines.append({"kind": "locate", "x": int(self.eval_expr(args[0], scope)), "y": int(self.eval_expr(args[1], scope)), "text": format_casio_val(self.eval_expr(args[2], scope))})
            elif cmd == "Message":
                self.dialogs.append({"body": format_casio_val(self.eval_expr(args[0], scope)), "title": format_casio_val(self.eval_expr(args[1], scope)) if len(args) >= 2 else ""})
            elif cmd == "ClrText":
                self.screen_lines.clear()
            elif cmd == "GetType":
                try:
                    t = self.get_type(self.eval_expr(args[0], scope))
                except Exception:
                    t = "EXPR"
                self._set_var(args[1].strip(), t, scope, local_names)
            elif cmd == "StrSrc":
                s1, s2 = str(self.eval_expr(args[0], scope)), str(self.eval_expr(args[1], scope))
                st = max(1, int(self.eval_expr(args[3], scope))) if len(args) >= 4 else 1
                pos = s1.find(s2, st - 1)
                self._set_var(args[2].strip(), (pos + 1) if pos != -1 else 0, scope, local_names)
            elif cmd == "StrLen":
                self._set_var(args[1].strip(), len(str(self.eval_expr(args[0], scope))), scope, local_names)
            elif cmd == "StrLeft":
                s1, n = str(self.eval_expr(args[0], scope)), int(self.eval_expr(args[1], scope))
                self._set_var(args[2].strip(), s1[:max(0, n)], scope, local_names)
            elif cmd == "StrRight":
                s1, n = str(self.eval_expr(args[0], scope)), int(self.eval_expr(args[1], scope))
                self._set_var(args[2].strip(), s1[-n:] if n > 0 else "", scope, local_names)
            elif cmd == "StrMid":
                s1, st = str(self.eval_expr(args[0], scope)), max(1, int(self.eval_expr(args[1], scope)))
                res = s1[st - 1:st - 1 + max(0, int(self.eval_expr(args[3], scope)))] if len(args) >= 4 else s1[st - 1:]
                self._set_var(args[2].strip(), res, scope, local_names)
            elif cmd == "StrJoin":
                self._set_var(args[2].strip(), str(self.eval_expr(args[0], scope)) + str(self.eval_expr(args[1], scope)), scope, local_names)
            elif cmd == "StrLwr":
                self._set_var(args[1].strip(), str(self.eval_expr(args[0], scope)).lower(), scope, local_names)
            elif cmd == "StrUpr":
                self._set_var(args[1].strip(), str(self.eval_expr(args[0], scope)).upper(), scope, local_names)
            elif cmd == "StrCmp":
                a, b = str(self.eval_expr(args[0], scope)), str(self.eval_expr(args[1], scope))
                self._set_var(args[2].strip(), 0 if a == b else (-1 if a < b else 1), scope, local_names)
            elif cmd in ("ExpToStr", "NumToStr"):
                self._set_var(args[1].strip(), format_casio_val(self.eval_expr(args[0], scope)), scope, local_names)
            elif cmd == "StrToNum":
                s1 = str(self.eval_expr(args[0], scope))
                self._set_var(args[1].strip(), float(s1) if "." in s1 else int(s1), scope, local_names)
            elif cmd in ("Input", "InputStr"):
                vn = args[0].strip()
                if vn not in scope and vn not in self.globals:
                    self._set_var(vn, "" if cmd == "InputStr" else 0, scope, local_names)
            return

        self.eval_expr(line, scope)


# ==============================================================================
# HTTP SERVER
# ==============================================================================

class StudioHandler(http.server.BaseHTTPRequestHandler):
    def log_message(self, fmt, *args):
        pass

    def _send_json(self, obj, status=200):
        body = json.dumps(obj).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _read_json(self):
        return json.loads(self.rfile.read(int(self.headers.get("Content-Length", "0"))).decode("utf-8"))

    def do_GET(self):
        parsed = urllib.parse.urlparse(self.path)
        if parsed.path == "/":
            hp = os.path.join(BASE_DIR, "studio.html")
            if not os.path.isfile(hp):
                self.send_error(404, "studio.html not found")
                return
            with open(hp, "rb") as f:
                data = f.read()
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)
        elif parsed.path == "/api/files":
            self._send_json({"files": list_udf_files(), "has_sympy": HAS_SYMPY, "git": git_status_info()})
        elif parsed.path == "/api/catalog":
            self._send_json({"catalog": CASIO_CATALOG})
        elif parsed.path == "/api/inventory":
            self._send_json({**get_full_inventory(), "git": git_status_info()})
        elif parsed.path == "/api/git/status":
            self._send_json(git_status_info())
        elif parsed.path == "/api/file":
            rel = urllib.parse.parse_qs(parsed.query).get("path", [""])[0]
            try:
                full = safe_file_path(rel)
                with open(full, "r", encoding="utf-8") as f:
                    content = f.read()
                meta = read_meta_for_txt(full, rel)
                self._send_json({"path": rel, "content": content, "meta": meta})
            except Exception as e:
                self._send_json({"error": str(e)}, 404)
        else:
            self.send_error(404)

    def do_POST(self):
        parsed = urllib.parse.urlparse(self.path)
        try:
            data = self._read_json()
        except Exception as e:
            self._send_json({"error": f"Invalid JSON: {e}"}, 400)
            return

        if parsed.path == "/api/git/pull":
            res = git_pull()
            self._send_json({**res, "files": list_udf_files(), "inventory": get_full_inventory()})

        elif parsed.path == "/api/git/push":
            res = git_push(data.get("message", ""))
            self._send_json({**res, "files": list_udf_files(), "inventory": get_full_inventory()})

        elif parsed.path == "/api/save":
            try:
                rel = data["path"] + ("" if data["path"].endswith(".txt") else ".txt")
                full = safe_file_path(rel)
                os.makedirs(os.path.dirname(full), exist_ok=True)
                with open(full, "w", encoding="utf-8") as f:
                    f.write(data["content"])

                cat, topic, name = _derive_category_and_topic(rel)
                lr = lint_code(data["content"], varname=name, folname=cat, current_folder=cat)
                deps = [sp["name"] for sp in lr["subprograms"]]
                meta_updates = {"dependencies": deps}
                if isinstance(data.get("input_types"), dict):
                    meta_updates["input_types"] = data["input_types"]
                if isinstance(data.get("meta_updates"), dict):
                    meta_updates.update(data["meta_updates"])
                meta = write_meta_for_txt(full, rel, meta_updates)

                self._send_json({"ok": True, "path": rel, "meta": meta, "files": list_udf_files(), "git": git_status_info()})
            except Exception as e:
                self._send_json({"error": str(e)}, 400)

        elif parsed.path == "/api/delete":
            try:
                rel = data["path"]
                full = safe_file_path(rel)
                udf_dir = os.path.dirname(full)
                if os.path.isfile(full):
                    os.remove(full)
                meta_p = os.path.join(udf_dir, "meta.json")
                if not rel.startswith(TOOLS_LIB_PREFIX) and os.path.isfile(meta_p):
                    os.remove(meta_p)
                self._send_json({"ok": True, "files": list_udf_files(), "git": git_status_info()})
            except Exception as e:
                self._send_json({"error": str(e)}, 400)

        elif parsed.path == "/api/inventory/update":
            try:
                rel = data["path"]
                full = safe_file_path(rel)
                fields = data.get("fields", {})
                allowed = {}
                for k in ("status", "qa_verified", "approved", "lifecycle", "activity", "owner", "wace_topic", "notes", "input_types"):
                    if k in fields:
                        allowed[k] = fields[k]
                write_meta_for_txt(full, rel, allowed)
                self._send_json({"ok": True, **get_full_inventory(), "git": git_status_info()})
            except Exception as e:
                self._send_json({"error": str(e)}, 400)

        elif parsed.path == "/api/inventory/attach_xcp":
            try:
                rel = data["path"]
                kind = data.get("kind", "program")
                raw = base64.b64decode(data["bytes_b64"])
                if not raw.startswith(b"VCP.XDATA\x00"):
                    raise ValueError("Uploaded file is not a valid Casio .xcp file.")
                txt_full = safe_file_path(rel)
                name = os.path.splitext(os.path.basename(txt_full))[0]
                suffix = "-(Program).xcp" if kind == "program" else "-(Text).xcp"
                dest = os.path.join(os.path.dirname(txt_full), f"{name}{suffix}")
                with open(dest, "wb") as f:
                    f.write(raw)
                write_meta_for_txt(txt_full, rel)
                self._send_json({"ok": True, **get_full_inventory(), "git": git_status_info()})
            except Exception as e:
                self._send_json({"error": str(e)}, 400)

        elif parsed.path == "/api/inventory/build_all_text":
            built, errors = [], []
            for f in list_udf_files():
                if f["in_tools_lib"]:
                    continue
                full = safe_file_path(f["path"])
                meta = read_meta_for_txt(full, f["path"])
                with open(full, "r", encoding="utf-8") as fh:
                    code = fh.read()
                compiled, mp_errs = compile_full_casio(code, input_types=meta.get("input_types"))
                enc_errs = find_unmapped_chars(compiled)
                if mp_errs or enc_errs:
                    errors.append(f"{f['path']}: {(mp_errs + enc_errs)[0]}")
                    continue
                xb = pack_xcp_bytes(compiled, varname=f["name"], folname=f["folder"])
                dest = os.path.join(os.path.dirname(full), f"{f['name']}-(Text).xcp")
                with open(dest, "wb") as out_f:
                    out_f.write(xb)
                built.append(f["path"])
            self._send_json({"ok": True, "built": built, "errors": errors, **get_full_inventory(), "git": git_status_info()})

        elif parsed.path == "/api/inventory/export_release":
            inv_data = get_full_inventory()
            ready_items = [x for x in inv_data["items"] if x["ready_to_sell"]]
            if not ready_items:
                self._send_json({"error": "No UDFs are Ready to Sell (status=finished + approved=true + qa_verified=true + lifecycle=active)."}, 400)
                return

            zbuf = io.BytesIO()
            manifest_lines = ["UDFS4U APPROVED RELEASE MANIFEST", f"Generated: {datetime.now().strftime('%Y-%m-%d %H:%M')}", ""]
            with zipfile.ZipFile(zbuf, "w", zipfile.ZIP_DEFLATED) as zf:
                for item in ready_items:
                    txt_full = safe_file_path(item["path"])
                    prog_p, text_p = _find_xcp_artifacts(txt_full, item["name"])
                    if prog_p:
                        with open(prog_p, "rb") as pf:
                            zf.writestr(f"{item['folder']}/{os.path.basename(prog_p)}", pf.read())
                        src_kind = "Program .xcp"
                    elif text_p:
                        with open(text_p, "rb") as tf:
                            zf.writestr(f"{item['folder']}/{item['name']}-(Text).xcp", tf.read())
                        src_kind = "Text .xcp (fallback)"
                    else:
                        with open(txt_full, "r", encoding="utf-8") as fh:
                            comp, _ = compile_full_casio(fh.read(), input_types=item.get("input_types"))
                        zf.writestr(f"{item['folder']}/{item['name']}-(Text).xcp", pack_xcp_bytes(comp, item["name"], item["folder"]))
                        src_kind = "Compiled Text .xcp"
                    manifest_lines.append(
                        f"- {item['folder']}/{item['name']} | {item['wace_topic']} | Owner: {item['owner'] or 'Unassigned'} | {src_kind}"
                    )
                zf.writestr("RELEASE_MANIFEST.txt", "\n".join(manifest_lines))
            zb = zbuf.getvalue()
            self.send_response(200)
            self.send_header("Content-Type", "application/zip")
            self.send_header("Content-Disposition", 'attachment; filename="udfs4u_approved_release.zip"')
            self.send_header("Content-Length", str(len(zb)))
            self.end_headers()
            self.wfile.write(zb)

        elif parsed.path == "/api/lint":
            res = lint_code(
                data.get("content", ""),
                varname=data.get("varname", "file"),
                folname=data.get("folname", "main"),
                current_folder=data.get("folname", "main"),
                dismissed_inputs=data.get("dismissed_inputs", []),
                input_types=data.get("input_types", {}),
            )
            self._send_json(res)

        elif parsed.path == "/api/run":
            code = data.get("content", "")
            fol = data.get("folname", "main")
            dismissed = data.get("dismissed_inputs", [])
            raw_inputs = data.get("inputs", {})
            input_types = {k: (v.get("type", "auto") if isinstance(v, dict) else "auto") for k, v in raw_inputs.items()}
            runner = CasioRunner(current_folder=fol, mocks=data.get("mocks", {}), symbolic_labels=dismissed, input_types=input_types)
            init_vars = {}
            for k, spec in raw_inputs.items():
                if k in dismissed:
                    continue
                rv = spec.get("value", "") if isinstance(spec, dict) else spec
                mode = spec.get("type", "auto") if isinstance(spec, dict) else "auto"
                if str(rv).strip() != "":
                    init_vars[k] = runner.parse_user_input(rv, mode)
            try:
                ret = runner.execute(code, init_vars, folder=fol)
                compiled_preview, _ = compile_full_casio(code, input_types=input_types)
                ret_matrix = None
                if isinstance(ret, list) and ret and isinstance(ret[0], list):
                    ret_matrix = [[format_casio_val(c) for c in row] for row in ret]
                self._send_json({
                    "ok": True,
                    "return_value": None if ret is None else format_casio_val(ret),
                    "return_type": None if ret is None else runner.get_type(ret),
                    "return_matrix": ret_matrix,
                    "screen_lines": runner.screen_lines,
                    "dialogs": runner.dialogs,
                    "steps": runner.steps,
                    "compiled_preview": compiled_preview,
                })
            except Exception as e:
                self._send_json({
                    "ok": False, "error": str(e),
                    "screen_lines": runner.screen_lines, "dialogs": runner.dialogs, "steps": runner.steps,
                })

        elif parsed.path == "/api/export":
            try:
                code = data.get("content", "")
                varname = data.get("varname", "file")
                folname = data.get("folname", "main")
                input_types = data.get("input_types", {})
                compiled_code, mp_errs = compile_full_casio(code, input_types=input_types)
                if mp_errs:
                    self._send_json({"error": mp_errs[0]}, 400)
                    return

                if not data.get("include_deps", False):
                    xb = pack_xcp_bytes(compiled_code, varname=varname, folname=folname)
                    self.send_response(200)
                    self.send_header("Content-Type", "application/octet-stream")
                    self.send_header("Content-Disposition", f'attachment; filename="{varname[:8] or "file"}.xcp"')
                    self.send_header("Content-Length", str(len(xb)))
                    self.end_headers()
                    self.wfile.write(xb)
                else:
                    lr = lint_code(code, varname=varname, folname=folname, current_folder=folname, input_types=input_types)
                    zbuf = io.BytesIO()
                    with zipfile.ZipFile(zbuf, "w", zipfile.ZIP_DEFLATED) as zf:
                        zf.writestr(f"{folname}/{varname[:8] or 'file'}.xcp", pack_xcp_bytes(compiled_code, varname, folname))
                        for sp_i in lr["subprograms"]:
                            if sp_i["found"]:
                                sub = resolve_subprogram(sp_i["name"], folname)
                                if sub:
                                    sn = sp_i["name"].split("\\")[-1][:8]
                                    sub_comp, _ = compile_mprint_to_casio(sub["code"])
                                    zf.writestr(f"{sub['folder']}/{sn}.xcp", pack_xcp_bytes(sub_comp, sn, sub["folder"]))
                    zb = zbuf.getvalue()
                    self.send_response(200)
                    self.send_header("Content-Type", "application/zip")
                    self.send_header("Content-Disposition", f'attachment; filename="{varname[:8]}_bundle.zip"')
                    self.send_header("Content-Length", str(len(zb)))
                    self.end_headers()
                    self.wfile.write(zb)
            except Exception as e:
                self._send_json({"error": str(e)}, 400)

        elif parsed.path == "/api/unpack":
            try:
                res = unpack_xcp_bytes(base64.b64decode(data["bytes_b64"]))
                self._send_json({"ok": True, **res})
            except Exception as e:
                self._send_json({"ok": False, "error": str(e)}, 400)
        else:
            self.send_error(404)


def main():
    ensure_udfs_dir()
    print(f"Repo root : {REPO_ROOT}")
    print(f"UDFs dir  : {UDFS_DIR}")
    print(f"Tools lib : {TOOLS_LIBRARY_DIR} ({'found' if os.path.isdir(TOOLS_LIBRARY_DIR) else 'not found'})")
    if is_git_repo():
        print("[Git] Auto-pulling latest changes from origin...")
        res = git_pull()
        print(f"[Git] {'OK' if res.get('ok') else 'WARN'}: {res.get('message') or res.get('error')}")
    else:
        print("[Git] No .git directory found — running in local-only mode.")

    socketserver.TCPServer.allow_reuse_address = True
    with socketserver.TCPServer(("127.0.0.1", PORT), StudioHandler) as httpd:
        url = f"http://127.0.0.1:{PORT}"
        print(f"UDFS4U Casio IDE running at {url}")
        print(f"SymPy CAS engine: {'ENABLED' if HAS_SYMPY else 'NOT INSTALLED (run: pip install sympy)'}")
        webbrowser.open(url)
        try:
            httpd.serve_forever()
        except KeyboardInterrupt:
            print("\nStopped.")


if __name__ == "__main__":
    main()