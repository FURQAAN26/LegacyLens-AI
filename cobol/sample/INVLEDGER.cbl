      *================================================================*
      * INVLEDGER.cbl - Inventory Ledger & Valuation Update Module     *
      * License: MIT                                                   *
      * Project: LegacyLens AI (CODERED '26 - Niveus Solutions Track)   *
      * Purpose: Stock receipts, issues, backorder guard, reorder      *
      *          flag (<25), ROUNDED carrying value & trunc restock.   *
      * Input:   <SKU> <ON_HAND> <UNIT_COST> <TX_TYPE> <TX_QTY>        *
      *================================================================*
       IDENTIFICATION DIVISION.
       PROGRAM-ID. INVLEDGER.

       ENVIRONMENT DIVISION.
       CONFIGURATION SECTION.
       INPUT-OUTPUT SECTION.
       FILE-CONTROL.
           SELECT SYSIN-FILE ASSIGN TO KEYBOARD
               ORGANIZATION IS LINE SEQUENTIAL.

       DATA DIVISION.
       FILE SECTION.
       FD  SYSIN-FILE.
       01  SYSIN-RECORD           PIC X(128).

       WORKING-STORAGE SECTION.
       01  WS-EOF-FLAG            PIC X VALUE 'N'.
           88  END-OF-INPUT             VALUE 'Y'.
       01  WS-REC-COUNT           PIC 9(4) VALUE 0.
       01  WS-INPUT-LINE          PIC X(128) VALUE SPACES.

       01  WS-RAW.
           05  WS-RAW-SKU         PIC X(12) VALUE SPACES.
           05  WS-RAW-ONHAND      PIC X(12) VALUE SPACES.
           05  WS-RAW-COST        PIC X(12) VALUE SPACES.
           05  WS-RAW-TYPE        PIC X(8)  VALUE SPACES.
           05  WS-RAW-TXQTY       PIC X(12) VALUE SPACES.

       01  WS-WORK.
           05  WS-SKU             PIC X(10) VALUE SPACES.
           05  WS-ONHAND          PIC S9(7) VALUE 0.
           05  WS-UNIT-COST       PIC S9(7)V99 VALUE 0.
           05  WS-TX-TYPE         PIC X(1) VALUE SPACE.
           05  WS-TX-QTY          PIC S9(7) VALUE 0.
           05  WS-NEW-QTY         PIC S9(7) VALUE 0.
           05  WS-STATUS          PIC X(12) VALUE SPACES.
           05  WS-REORDER-FLAG    PIC X(1) VALUE 'N'.
           05  WS-VALUATION       PIC 9(9)V99 VALUE 0.
           05  WS-RESTOCK-FEE     PIC 9(7)V99 VALUE 0.

       01  WS-DSP.
           05  WS-DSP-REC         PIC 9(3) VALUE 0.
           05  WS-DSP-QTY         PIC -(6)9.
           05  WS-DSP-VAL         PIC -(8)9.99.
           05  WS-DSP-FEE         PIC -(6)9.99.

       PROCEDURE DIVISION.
       0000-MAIN.
           OPEN INPUT SYSIN-FILE
           PERFORM UNTIL END-OF-INPUT
               MOVE SPACES TO WS-INPUT-LINE
               READ SYSIN-FILE INTO WS-INPUT-LINE
                   AT END
                       SET END-OF-INPUT TO TRUE
                   NOT AT END
                       IF WS-INPUT-LINE NOT = SPACES
                          AND WS-INPUT-LINE(1:1) NOT = '#'
                           PERFORM 1000-PROCESS-LEDGER
                       END-IF
               END-READ
           END-PERFORM
           CLOSE SYSIN-FILE
           STOP RUN.

       1000-PROCESS-LEDGER.
           ADD 1 TO WS-REC-COUNT
           MOVE SPACES TO WS-RAW WS-SKU WS-STATUS
           MOVE SPACE  TO WS-TX-TYPE
           MOVE 'N'    TO WS-REORDER-FLAG
           MOVE 0 TO WS-ONHAND WS-UNIT-COST WS-TX-QTY
                     WS-NEW-QTY WS-VALUATION WS-RESTOCK-FEE

           UNSTRING WS-INPUT-LINE DELIMITED BY ALL SPACES
               INTO WS-RAW-SKU
                    WS-RAW-ONHAND
                    WS-RAW-COST
                    WS-RAW-TYPE
                    WS-RAW-TXQTY
           END-UNSTRING

           MOVE WS-RAW-SKU(1:10) TO WS-SKU
           MOVE FUNCTION UPPER-CASE(WS-RAW-TYPE(1:1)) TO WS-TX-TYPE

           IF WS-TX-TYPE NOT = 'R' AND WS-TX-TYPE NOT = 'I'
              AND WS-TX-TYPE NOT = 'A'
               MOVE 'ERR-TYPE' TO WS-STATUS
               PERFORM 9000-EMIT-LEDGER
               EXIT PARAGRAPH
           END-IF

           IF FUNCTION TEST-NUMVAL(WS-RAW-ONHAND) NOT = 0
              OR FUNCTION TEST-NUMVAL(WS-RAW-COST) NOT = 0
              OR FUNCTION TEST-NUMVAL(WS-RAW-TXQTY) NOT = 0
               MOVE 'ERR-INPUT' TO WS-STATUS
               PERFORM 9000-EMIT-LEDGER
               EXIT PARAGRAPH
           END-IF

           COMPUTE WS-ONHAND    = FUNCTION NUMVAL(WS-RAW-ONHAND)
           COMPUTE WS-UNIT-COST = FUNCTION NUMVAL(WS-RAW-COST)
           COMPUTE WS-TX-QTY    = FUNCTION NUMVAL(WS-RAW-TXQTY)

           IF WS-ONHAND < 0 OR WS-UNIT-COST <= 0 OR WS-TX-QTY < 0
               MOVE 'ERR-RANGE' TO WS-STATUS
               PERFORM 9000-EMIT-LEDGER
               EXIT PARAGRAPH
           END-IF

           MOVE WS-ONHAND TO WS-NEW-QTY

           IF WS-TX-TYPE = 'R'
               COMPUTE WS-NEW-QTY = WS-ONHAND + WS-TX-QTY
               MOVE 'RECEIPT' TO WS-STATUS
               COMPUTE WS-RESTOCK-FEE =
                   (WS-TX-QTY * WS-UNIT-COST) * 0.025
           ELSE
               IF WS-TX-TYPE = 'I'
                   IF WS-TX-QTY > WS-ONHAND
                       MOVE 'BACKORDER' TO WS-STATUS
                   ELSE
                       COMPUTE WS-NEW-QTY = WS-ONHAND - WS-TX-QTY
                       MOVE 'ISSUED' TO WS-STATUS
                   END-IF
               ELSE
                   MOVE WS-TX-QTY TO WS-NEW-QTY
                   MOVE 'ADJUSTED' TO WS-STATUS
               END-IF
           END-IF

           IF WS-NEW-QTY < 25
               MOVE 'Y' TO WS-REORDER-FLAG
           END-IF

      *    Carrying valuation includes 0.5% overhead, ROUNDED half-up
           COMPUTE WS-VALUATION ROUNDED =
               (WS-NEW-QTY * WS-UNIT-COST) * 1.005

           PERFORM 9000-EMIT-LEDGER.

       9000-EMIT-LEDGER.
           MOVE WS-REC-COUNT   TO WS-DSP-REC
           MOVE WS-NEW-QTY     TO WS-DSP-QTY
           MOVE WS-VALUATION   TO WS-DSP-VAL
           MOVE WS-RESTOCK-FEE TO WS-DSP-FEE

           DISPLAY
               'REC='      WS-DSP-REC
               '|SKU='     FUNCTION TRIM(WS-SKU)
               '|STATUS='  FUNCTION TRIM(WS-STATUS)
               '|QTY='     FUNCTION TRIM(WS-DSP-QTY)
               '|REORDER=' WS-REORDER-FLAG
               '|VAL='     FUNCTION TRIM(WS-DSP-VAL)
               '|FEE='     FUNCTION TRIM(WS-DSP-FEE)
           END-DISPLAY.
