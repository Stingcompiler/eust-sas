export const statementHref = (id: number) => `/custody/statement/?id=${id}`
export const countsHref = (id?: number) => `/custody/counts/${id === undefined ? "" : `?id=${id}`}`
