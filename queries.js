// GraphQL queries used against Digication, trimmed to the fields we need.
export const listMyPrograms = `
  query ListMyPrograms($limit: Int, $offset: Int, $filter: [ProgramFilterInput!]) {
    listMyPrograms(limit: $limit, offset: $offset, filter: $filter) {
      nodes { id name url startDate endDate numSubmissions }
      totalCount
    }
  }`;

export const getProgramByURL = `
  query GetProgramByURL($url: String!) {
    getProgramByURL(url: $url) { id name url numSubmissions }
  }`;

export const listProgramSubmissions = `
  query ListProgramSubmissions($programId: ULID!, $limit: Int, $offset: Int) {
    listProgramSubmissions(programId: $programId, limit: $limit, offset: $offset) {
      nodes { id }
      totalCount
      pageInfo { hasNextPage }
    }
  }`;

export const listAssignmentSubmissions = `
  query ListUserAssignmentSubmissionsForProgramSubmission($programSubmissionId: Int!) {
    listUserAssignmentSubmissionsForProgramSubmission(programSubmissionId: $programSubmissionId) {
      ...SubmissionInfo
    }
  }
  # Fields must go through a fragment on Submission; selecting them directly fails validation.
  fragment SubmissionInfo on Submission {
    id
    submitterId
    createdAt
    __typename
    ... on PortfolioSubmission { portfolioId }
  }`;

export const getPortfolio = `
  query GetPortfolio($id: Int!) {
    getPortfolio(id: $id) { id title fullUrl }
  }`;
