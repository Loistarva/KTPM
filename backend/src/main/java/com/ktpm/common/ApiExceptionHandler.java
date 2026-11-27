package com.ktpm.common;

import com.fasterxml.jackson.databind.ObjectMapper;
import com.fasterxml.jackson.databind.SerializationFeature;
import jakarta.servlet.http.HttpServletRequest;
import jakarta.servlet.http.HttpServletResponse;
import java.io.IOException;
import java.time.Instant;
import java.util.Set;
import org.slf4j.*;
import org.springframework.dao.*;
import org.springframework.http.*;
import org.springframework.http.converter.HttpMessageNotReadableException;
import org.springframework.web.bind.MethodArgumentNotValidException;
import org.springframework.web.bind.annotation.*;
import org.springframework.web.method.annotation.MethodArgumentTypeMismatchException;
import org.springframework.web.servlet.HandlerMapping;

@RestControllerAdvice
public class ApiExceptionHandler {
  private static final Logger log = LoggerFactory.getLogger(ApiExceptionHandler.class);
  private static final ObjectMapper JSON =
      new ObjectMapper()
          .findAndRegisterModules()
          .disable(SerializationFeature.WRITE_DATES_AS_TIMESTAMPS);

  public record ErrorBody(
      Instant timestamp, int status, String error, String message, String path) {}

  public static ErrorBody body(HttpStatus s, String m, String path) {
    return new ErrorBody(Instant.now(), s.value(), s.name(), m, path);
  }

  @ExceptionHandler(BusinessException.class)
  ResponseEntity<ErrorBody> business(BusinessException e, HttpServletRequest r) {
    if (r.getRequestURI().endsWith("/bids")) {
      log.debug("Bid operation rejected at {}: {}", r.getRequestURI(), e.getMessage());
    }
    return ResponseEntity.status(e.status.value())
        .body(body(HttpStatus.valueOf(e.status.value()), e.getMessage(), r.getRequestURI()));
  }

  @ExceptionHandler(MethodArgumentNotValidException.class)
  ResponseEntity<ErrorBody> validation(MethodArgumentNotValidException e, HttpServletRequest r) {
    String message =
        e.getBindingResult().getFieldErrors().stream()
            .map(x -> x.getField() + ": " + x.getDefaultMessage())
            .sorted()
            .reduce((a, b) -> a + "; " + b)
            .orElse("Invalid request");
    return ResponseEntity.badRequest()
        .body(body(HttpStatus.BAD_REQUEST, message, r.getRequestURI()));
  }

  @ExceptionHandler({
    HttpMessageNotReadableException.class,
    MethodArgumentTypeMismatchException.class
  })
  ResponseEntity<ErrorBody> malformed(Exception e, HttpServletRequest r) {
    return ResponseEntity.badRequest()
        .body(body(HttpStatus.BAD_REQUEST, "Invalid request format", r.getRequestURI()));
  }

  @ExceptionHandler({
    DataIntegrityViolationException.class,
    PessimisticLockingFailureException.class
  })
  ResponseEntity<ErrorBody> database(Exception e, HttpServletRequest r) {
    log.warn("Database conflict at {}", r.getRequestURI());
    return ResponseEntity.status(409)
        .body(
            body(
                HttpStatus.CONFLICT,
                "Conflicting data or concurrent operation; retry with fresh state",
                r.getRequestURI()));
  }

  @ExceptionHandler(org.springframework.security.access.AccessDeniedException.class)
  ResponseEntity<ErrorBody> forbidden(Exception e, HttpServletRequest r) {
    return ResponseEntity.status(403)
        .body(body(HttpStatus.FORBIDDEN, "Access denied", r.getRequestURI()));
  }

  @ExceptionHandler({
    org.springframework.jdbc.CannotGetJdbcConnectionException.class,
    org.springframework.transaction.CannotCreateTransactionException.class,
    org.springframework.transaction.TransactionTimedOutException.class,
    QueryTimeoutException.class
  })
  ResponseEntity<ErrorBody> overloaded(Exception e, HttpServletRequest r) {
    return ResponseEntity.status(503)
        .header("Retry-After", "1")
        .body(
            body(
                HttpStatus.SERVICE_UNAVAILABLE,
                "Database is busy; retry shortly",
                r.getRequestURI()));
  }

  @ExceptionHandler(Exception.class)
  ResponseEntity<ErrorBody> unexpected(Exception e, HttpServletRequest r, HttpServletResponse s)
      throws IOException {
    if (e instanceof org.springframework.web.ErrorResponse frameworkError) {
      HttpStatus status = HttpStatus.resolve(frameworkError.getStatusCode().value());
      if (status != null
          && (status.is4xxClientError() || status == HttpStatus.SERVICE_UNAVAILABLE)) {
        ErrorBody errorBody = body(status, frameworkError.getBody().getDetail(), r.getRequestURI());
        if (isEventStreamRequest(r) && !s.isCommitted()) {
          writeEventStreamError(status, errorBody, s);
          return null;
        }
        var response = ResponseEntity.status(status);
        if (status == HttpStatus.SERVICE_UNAVAILABLE) response.header("Retry-After", "1");
        return response.body(errorBody);
      }
    }
    log.error("Unexpected error at {}", r.getRequestURI(), e);
    ErrorBody errorBody =
        body(HttpStatus.INTERNAL_SERVER_ERROR, "Unexpected server error", r.getRequestURI());
    if (isEventStreamRequest(r) && !s.isCommitted()) {
      writeEventStreamError(HttpStatus.INTERNAL_SERVER_ERROR, errorBody, s);
      return null;
    }
    return ResponseEntity.internalServerError().body(errorBody);
  }

  private static boolean isEventStreamRequest(HttpServletRequest r) {
    String accept = r.getHeader(HttpHeaders.ACCEPT);
    if (accept != null && accept.contains(MediaType.TEXT_EVENT_STREAM_VALUE)) return true;
    Object producible = r.getAttribute(HandlerMapping.PRODUCIBLE_MEDIA_TYPES_ATTRIBUTE);
    return producible instanceof Set<?> types && types.contains(MediaType.TEXT_EVENT_STREAM);
  }

  private static void writeEventStreamError(
      HttpStatus status, ErrorBody errorBody, HttpServletResponse s) throws IOException {
    s.setStatus(status.value());
    if (status == HttpStatus.SERVICE_UNAVAILABLE) s.setHeader("Retry-After", "1");
    s.setContentType(MediaType.APPLICATION_JSON_VALUE);
    JSON.writeValue(s.getOutputStream(), errorBody);
    s.flushBuffer();
  }
}
