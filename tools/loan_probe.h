/* Experimental generated-C loan observer, deliberately outside the compiler.
   No retains, releases or heap traversal. Scan only inline managed fields. */
#ifndef SIRIUS_ARC_AUDIT
#error loan probe requires SIRIUS_ARC_AUDIT
#endif
#include <stdlib.h>
#include <stdio.h>
#include <string.h>

typedef struct { uintptr_t address; uint64_t identity; } LoanRef;
typedef struct LoanProbe {
    const void *value, *source;
    S_ArcAuditScan scan;
    struct LoanProbe *parent;
    uint64_t epoch, parent_epoch, source_epoch;
    const uint64_t *owner_epoch;
    size_t count, capacity;
    LoanRef *extra;
    LoanRef small[4];
} LoanProbe;
typedef struct { LoanProbe *loan; size_t index; bool capture; } LoanVisit;
static const char *loan_site;
static inline void loan_at(const char *site) { loan_site = site; }
static _Noreturn void loan_fail(const char *reason) {
    fprintf(stderr, "Sirius loan audit: %s (%s)\n", reason, loan_site ? loan_site : "probe");
    fflush(stderr);
    _Exit(87);
}
static inline void loan_visit(const void *object, void *opaque) {
    LoanVisit *visit = opaque;
    LoanProbe *loan = visit->loan;
    size_t index = visit->index++;
    uint64_t identity = s_arc_audit_identity(object);
    if (object && !identity) loan_fail("unregistered borrowed reference");
    if (visit->capture) {
        if (index >= 4 && index - 4 >= loan->capacity) {
            if (loan->capacity > SIZE_MAX / 2 / sizeof(LoanRef)) loan_fail("snapshot overflow");
            size_t capacity = loan->capacity ? loan->capacity * 2 : 4;
            LoanRef *next = realloc(loan->extra, capacity * sizeof(*next));
            if (!next) loan_fail("out of memory");
            loan->extra = next;
            loan->capacity = capacity;
        }
        LoanRef *ref = index < 4 ? &loan->small[index] : &loan->extra[index - 4];
        *ref = (LoanRef){(uintptr_t)object, identity};
    } else {
        if (index >= loan->count) loan_fail("borrowed reference shape changed");
        LoanRef ref = index < 4 ? loan->small[index] : loan->extra[index - 4];
        if (ref.address != (uintptr_t)object || ref.identity != identity)
            loan_fail("borrowed reference provenance changed");
    }
}
static inline void loan_scan(LoanProbe *loan, const void *cell, bool capture) {
    LoanVisit visit = {loan, 0, capture};
    loan->scan(cell, loan_visit, &visit);
    if (capture) loan->count = visit.index;
    else if (visit.index != loan->count) loan_fail("borrowed reference shape changed");
}
static inline void loan_write(uint64_t *epoch) {
    if (*epoch == UINT64_MAX) loan_fail("owner epoch overflow");
    ++*epoch;
}
static inline void loan_check(LoanProbe *loan) {
    if (!loan->epoch) loan_fail("borrowed cell used before definition");
    if (loan->parent) {
        if (loan->parent->epoch != loan->parent_epoch) loan_fail("borrowed source cell reused");
        loan_check(loan->parent);
    }
    if (loan->owner_epoch && *loan->owner_epoch != loan->source_epoch)
        loan_fail("owning source cell overwritten or consumed");
    loan_scan(loan, loan->source, false);
    loan_scan(loan, loan->value, false);
}
static inline void loan_capture(LoanProbe *loan, const void *value, const void *source,
                         S_ArcAuditScan scan, LoanProbe *parent, const uint64_t *owner_epoch) {
    if (parent) loan_check(parent);
    if (parent == loan || loan->epoch == UINT64_MAX) loan_fail("invalid loan definition");
    ++loan->epoch;
    loan->parent = parent;
    loan->parent_epoch = parent ? parent->epoch : 0;
    loan->owner_epoch = owner_epoch;
    loan->source_epoch = owner_epoch ? *owner_epoch : 0;
    loan->value = value;
    loan->source = source;
    loan->scan = scan;
    loan_scan(loan, source, true);
    loan_scan(loan, value, false);
}
static inline void loan_finish(LoanProbe *loan) { free(loan->extra); }
